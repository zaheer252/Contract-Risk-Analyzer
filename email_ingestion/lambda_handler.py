"""
Email Ingestion Lambda Handler for Contract Risk Analysis.

Triggered when SES receives an email and stores it in S3.
Extracts attachments (PDF, DOCX, TXT), sends each to the MCP server
for parsing and risk analysis, then sends a reply with findings.

Flow:
  SES receives email → stores in S3 → S3 event triggers this Lambda
  → extract attachments → call MCP parse_document + analyze_contract_risk
  → send risk report via SES to original sender
"""

import json
import os
import base64
import email
import socket
import urllib.request
import urllib.error
from email import policy as email_policy
import boto3


class McpConnectionError(Exception):
    """Raised when the MCP endpoint is unreachable (timeout, connection refused, DNS failure).

    This is a retriable error — the Lambda service will retry the invocation,
    and after retries are exhausted the failure record goes to the DLQ.
    """
    pass

# Configuration
MCP_ENDPOINT = os.environ.get(
    "MCP_ENDPOINT",
    "http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp"
)
MCP_API_KEY = os.environ.get("MCP_API_KEY", "contract-analyzer-2024-secure-key")
S3_BUCKET = os.environ.get("EMAIL_BUCKET", "contract-analyzer-emails-715840489033-eu-north-1")
REPLY_FROM = os.environ.get("REPLY_FROM", "contracts@cloudageglobal.com")
AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")

s3_client = boto3.client("s3", region_name=AWS_REGION)
ses_client = boto3.client("ses", region_name=AWS_REGION)

# Supported attachment types
SUPPORTED_EXTENSIONS = {"pdf", "docx", "doc", "txt", "text", "md"}


def _call_mcp_tool(tool_name: str, arguments: dict) -> dict:
    """Call an MCP tool via HTTP POST."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }

    req = urllib.request.Request(
        MCP_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        method="POST",
    )
    if MCP_API_KEY:
        req.add_header("X-API-Key", MCP_API_KEY)

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw_response = resp.read().decode("utf-8")
            # Handle SSE format (event: message\ndata: {...})
            if raw_response.startswith("event:"):
                for line in raw_response.split("\n"):
                    if line.startswith("data:"):
                        raw_response = line[len("data:"):].strip()
                        break
            result = json.loads(raw_response)
            if "result" in result:
                content = result["result"].get("content", [])
                if content and "text" in content[0]:
                    return json.loads(content[0]["text"])
                return content
            return result
    except (socket.timeout, TimeoutError, OSError) as e:
        raise McpConnectionError(
            f"MCP connection failed for tool '{tool_name}': {str(e)}"
        ) from e
    except urllib.error.URLError as e:
        # Distinguish connection errors from HTTP errors
        if isinstance(e, urllib.error.HTTPError):
            return {"error": f"MCP call failed: HTTP {e.code} {e.reason}"}
        raise McpConnectionError(
            f"MCP connection failed for tool '{tool_name}': {str(e)}"
        ) from e
    except Exception as e:
        return {"error": f"MCP call failed: {str(e)}"}


def _extract_attachments(raw_email: bytes) -> list:
    """Extract supported file attachments from a raw email."""
    msg = email.message_from_bytes(raw_email, policy=email_policy.default)
    attachments = []

    for part in msg.walk():
        content_disposition = part.get("Content-Disposition", "")
        if "attachment" not in content_disposition and "inline" not in content_disposition:
            continue

        filename = part.get_filename()
        if not filename:
            continue

        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension not in SUPPORTED_EXTENSIONS:
            continue

        file_bytes = part.get_payload(decode=True)
        if file_bytes:
            attachments.append({
                "filename": filename,
                "content": base64.b64encode(file_bytes).decode("utf-8"),
                "extension": extension,
            })

    return attachments


def _get_sender(raw_email: bytes) -> str:
    """Extract the sender email address."""
    msg = email.message_from_bytes(raw_email, policy=email_policy.default)
    from_header = msg.get("From", "")
    # Handle "Name <email@domain.com>" format
    if "<" in from_header:
        return from_header.split("<")[1].rstrip(">")
    return from_header


def _get_subject(raw_email: bytes) -> str:
    """Extract email subject."""
    msg = email.message_from_bytes(raw_email, policy=email_policy.default)
    return msg.get("Subject", "Contract Analysis Request")


def _format_risk_report(results: list, subject: str) -> str:
    """Format risk analysis results into a readable email body."""
    report_lines = [
        f"Contract Risk Analysis Report",
        f"{'=' * 40}",
        f"Original subject: {subject}",
        f"Documents analyzed: {len(results)}",
        "",
    ]

    for i, result in enumerate(results, 1):
        report_lines.append(f"--- Document {i}: {result['filename']} ---")

        if "error" in result:
            report_lines.append(f"  ERROR: {result['error']}")
        else:
            risk = result.get("risk_analysis", {})
            report_lines.append(f"  Risk Score: {risk.get('risk_score', 'N/A')}/100")
            report_lines.append(f"  Risk Level: {risk.get('risk_level', 'N/A').upper()}")
            report_lines.append(f"  Total Issues: {risk.get('total_issues', 0)}")

            flagged = risk.get("flagged_clauses", [])
            if flagged:
                report_lines.append(f"  Flagged Clauses ({len(flagged)}):")
                for clause in flagged:
                    report_lines.append(f"    [{clause['severity'].upper()}] {clause['description']}")

            missing = risk.get("missing_protections", [])
            if missing:
                report_lines.append(f"  Missing Protections ({len(missing)}):")
                for prot in missing:
                    report_lines.append(f"    [{prot['severity'].upper()}] {prot['description']}")

            report_lines.append(f"  Summary: {risk.get('summary', '')}")

        report_lines.append("")

    report_lines.append("---")
    report_lines.append("This report was auto-generated by Contract Risk Analyzer.")
    report_lines.append("For questions, contact your legal operations team.")

    return "\n".join(report_lines)


def _send_reply(recipient: str, subject: str, body: str):
    """Send risk report via SES."""
    try:
        ses_client.send_email(
            Source=REPLY_FROM,
            Destination={"ToAddresses": [recipient]},
            Message={
                "Subject": {"Data": f"Re: {subject} - Risk Analysis Complete"},
                "Body": {"Text": {"Data": body}},
            },
        )
    except Exception as e:
        print(f"Failed to send reply to {recipient}: {str(e)}")


def handler(event, context):
    """Lambda handler — triggered by S3 event when SES stores an email."""

    for record in event.get("Records", []):
        # Get S3 object details
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]

        print(f"Processing email: s3://{bucket}/{key}")

        # Download the raw email from S3
        try:
            response = s3_client.get_object(Bucket=bucket, Key=key)
            raw_email = response["Body"].read()
        except Exception as e:
            print(json.dumps({
                "level": "ERROR",
                "message": "Failed to read email from S3",
                "bucket": bucket,
                "key": key,
                "error_type": type(e).__name__,
                "error_detail": str(e),
            }))
            raise

        # Extract metadata
        sender = _get_sender(raw_email)
        subject = _get_subject(raw_email)
        print(f"From: {sender}, Subject: {subject}")

        # Extract attachments
        attachments = _extract_attachments(raw_email)
        if not attachments:
            print("No supported attachments found, skipping.")
            # Optionally reply saying no attachments were found
            _send_reply(
                sender, subject,
                "No contract documents (PDF, DOCX, TXT) were found in your email. "
                "Please attach the contract file and resend."
            )
            continue

        print(f"Found {len(attachments)} attachment(s)")

        # Analyze each attachment
        results = []
        try:
            for attachment in attachments:
                filename = attachment["filename"]
                extension = attachment["extension"]
                encoding = "text" if extension in ("txt", "text", "md") else "base64"

                print(f"  Analyzing: {filename}")

                # Parse document
                parse_result = _call_mcp_tool("parse_document", {
                    "content": attachment["content"],
                    "filename": filename,
                    "encoding": encoding,
                })

                if isinstance(parse_result, dict) and parse_result.get("status") == "error":
                    results.append({"filename": filename, "error": parse_result.get("error")})
                    continue

                extracted_text = parse_result.get("extracted_text", "")
                if not extracted_text:
                    results.append({"filename": filename, "error": "No text extracted"})
                    continue

                # Analyze risk
                risk_result = _call_mcp_tool("analyze_contract_risk", {
                    "contract_text": extracted_text,
                    "contract_type": "general",
                })

                results.append({
                    "filename": filename,
                    "risk_analysis": risk_result if isinstance(risk_result, dict) else {},
                })
        except McpConnectionError as e:
            print(json.dumps({
                "level": "ERROR",
                "message": "MCP endpoint connection failure",
                "key": key,
                "endpoint": MCP_ENDPOINT,
                "error_type": type(e).__name__,
                "error_detail": str(e),
            }))
            raise

        # Send reply with results
        report = _format_risk_report(results, subject)
        _send_reply(sender, subject, report)
        print(f"Reply sent to {sender}")

    return {"statusCode": 200, "body": "Processed"}
