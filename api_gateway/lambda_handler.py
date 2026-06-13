"""
API Gateway Lambda Handler for Contract Risk Analysis.

Accepts document uploads (PDF, DOCX, TXT) via REST API,
forwards to the MCP server for parsing and risk analysis,
and returns the results.

Endpoints:
  POST /analyze  — Submit a document for risk analysis
  GET  /health   — Health check
"""

import json
import os
import base64
import socket
import urllib.request
import urllib.error

MCP_ENDPOINT = os.environ.get(
    "MCP_ENDPOINT",
    "http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp"
)
MCP_API_KEY = os.environ.get("MCP_API_KEY", "contract-analyzer-2024-secure-key")
ENABLE_DYNAMODB = os.environ.get("ENABLE_DYNAMODB", "false").lower() == "true"
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "contract-risk-analyses")


def _parse_sse_response(raw_body: str) -> dict:
    """Parse SSE-formatted response from MCP server.

    SSE format:
      event: message
      data: {"jsonrpc":"2.0","id":1,"result":{...}}

    If the body starts with "event:" it is treated as SSE. The function
    scans for lines starting with "data:" and parses the first valid JSON
    object found. If the body is not SSE, it falls back to plain JSON parsing.
    """
    if raw_body.strip().startswith("event:"):
        for line in raw_body.split("\n"):
            line = line.strip()
            if line.startswith("data:"):
                json_str = line[len("data:"):].strip()
                if json_str:
                    try:
                        return json.loads(json_str)
                    except json.JSONDecodeError:
                        continue
        # If no valid data line found, attempt full body parse as fallback
        raise ValueError("SSE response contained no valid data line")
    # Not SSE format — parse as plain JSON
    return json.loads(raw_body)


def _store_result(filename, contract_type, result, request_id):
    """Store analysis result in DynamoDB (non-blocking)."""
    if not ENABLE_DYNAMODB:
        return
    try:
        import boto3
        from datetime import datetime
        dynamodb = boto3.resource('dynamodb')
        table = dynamodb.Table(DYNAMODB_TABLE_NAME)
        table.put_item(Item={
            'analysis_id': f"api-{request_id}",
            'timestamp': datetime.utcnow().isoformat() + 'Z',
            'channel': 'rest-api',
            'filename': filename,
            'contract_type': contract_type,
            'risk_score': result.get('risk_analysis', {}).get('risk_score', 0),
            'risk_level': result.get('risk_analysis', {}).get('risk_level', 'unknown'),
            'status': 'success',
        })
    except Exception as e:
        print(f"[WARN] DynamoDB write failed (non-blocking): {e}")


def _call_mcp_tool(tool_name: str, arguments: dict) -> dict:
    """Call an MCP tool via HTTP POST and return the result."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if MCP_API_KEY:
        headers["X-API-Key"] = MCP_API_KEY

    req = urllib.request.Request(
        MCP_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw_body = resp.read().decode("utf-8")
            result = _parse_sse_response(raw_body)
            if "result" in result:
                content = result["result"].get("content", [])
                if content and "text" in content[0]:
                    return json.loads(content[0]["text"])
                return content
            return result
    except urllib.error.HTTPError as e:
        return {"error": f"MCP call failed: HTTP {e.code} {e.reason}"}
    except urllib.error.URLError as e:
        return {"error": f"MCP server unreachable: {str(e)}", "connection_error": True}
    except (socket.timeout, TimeoutError, OSError) as e:
        return {"error": f"MCP server unreachable: {str(e)}", "connection_error": True}
    except Exception as e:
        return {"error": f"MCP call failed: {str(e)}"}


def handler(event, context):
    """Lambda handler for API Gateway proxy integration."""

    http_method = event.get("httpMethod", event.get("requestContext", {}).get("http", {}).get("method", ""))
    path = event.get("path", event.get("rawPath", ""))

    # Health check
    if path.endswith("/health") or http_method == "GET":
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"status": "healthy", "service": "contract-analyzer"}),
        }

    # CORS preflight
    if http_method == "OPTIONS":
        return {
            "statusCode": 200,
            "headers": {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, x-api-key",
            },
            "body": "",
        }

    # POST /analyze
    if http_method != "POST":
        return {
            "statusCode": 405,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Method not allowed. Use POST /analyze"}),
        }

    # Parse request body
    try:
        body = event.get("body", "{}")
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode("utf-8")
        request_data = json.loads(body)
    except (json.JSONDecodeError, ValueError) as e:
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": f"Invalid JSON body: {str(e)}"}),
        }

    # Validate required fields
    filename = request_data.get("filename")
    content = request_data.get("content")
    contract_type = request_data.get("contract_type", "general")

    if not filename or not content:
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({
                "error": "Missing required fields",
                "required": {"filename": "string", "content": "base64 or text"},
                "optional": {"contract_type": "general|vendor|saas|nda|employment|lease"},
            }),
        }

    # Determine encoding
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    encoding = "text" if extension in ("txt", "text", "md") else "base64"

    # Step 1: Parse the document
    parse_result = _call_mcp_tool("parse_document", {
        "content": content,
        "filename": filename,
        "encoding": encoding,
    })

    if isinstance(parse_result, dict) and parse_result.get("connection_error"):
        return {
            "statusCode": 502,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Analysis service unavailable", "details": parse_result.get("error")}),
        }

    if isinstance(parse_result, dict) and parse_result.get("error"):
        return {
            "statusCode": 422,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Document parsing failed", "details": parse_result}),
        }

    if isinstance(parse_result, dict) and parse_result.get("status") == "error":
        return {
            "statusCode": 422,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Document parsing failed", "details": parse_result}),
        }

    extracted_text = parse_result.get("extracted_text", "")
    if not extracted_text:
        return {
            "statusCode": 422,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "No text could be extracted from the document"}),
        }

    # Step 2: Analyze contract risk
    risk_result = _call_mcp_tool("analyze_contract_risk", {
        "contract_text": extracted_text,
        "contract_type": contract_type,
    })

    if isinstance(risk_result, dict) and risk_result.get("connection_error"):
        return {
            "statusCode": 502,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Analysis service unavailable", "details": risk_result.get("error")}),
        }

    if isinstance(risk_result, dict) and risk_result.get("error"):
        return {
            "statusCode": 422,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Risk analysis failed", "details": risk_result}),
        }

    # Step 3: Summarize
    summary_result = _call_mcp_tool("summarize_text", {
        "text": extracted_text,
    })

    if isinstance(summary_result, dict) and summary_result.get("connection_error"):
        return {
            "statusCode": 502,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Analysis service unavailable", "details": summary_result.get("error")}),
        }

    if isinstance(summary_result, dict) and summary_result.get("error"):
        return {
            "statusCode": 422,
            "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
            "body": json.dumps({"error": "Summarization failed", "details": summary_result}),
        }

    # Compose response
    response_body = {
        "filename": filename,
        "contract_type": contract_type,
        "document": {
            "format": parse_result.get("format"),
            "char_count": parse_result.get("char_count"),
        },
        "risk_analysis": risk_result if isinstance(risk_result, dict) else {"raw": risk_result},
        "summary": summary_result if isinstance(summary_result, str) else str(summary_result),
    }

    # Store result in DynamoDB (non-blocking)
    _store_result(filename, contract_type, response_body, context.aws_request_id if context else "local")

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"},
        "body": json.dumps(response_body, indent=2),
    }
