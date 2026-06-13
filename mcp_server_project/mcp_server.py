import json
import re
import base64
import io
import os
import uuid
from datetime import datetime, timezone
from mcp.server.fastmcp import FastMCP

mcp = FastMCP(host="0.0.0.0", stateless_http=True)

# AWS configuration for Bedrock model calls
AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")
MODEL_ID = os.environ.get(
    "BEDROCK_MODEL_ID",
    "eu.amazon.nova-pro-v1:0"
)

# DynamoDB configuration
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "contract-risk-analyses")
DYNAMODB_ENABLED = os.environ.get("DYNAMODB_ENABLED", "true").lower() == "true"


# ---------------------------------------------------------------------------
# DynamoDB persistence layer
# ---------------------------------------------------------------------------

def _store_analysis_result(
    filename: str,
    contract_type: str,
    analysis_mode: str,
    risk_score: int,
    risk_level: str,
    total_issues: int,
    flagged_clauses: list,
    missing_protections: list,
    ai_findings: list = None,
    char_count: int = 0,
    summary: str = "",
) -> str:
    """Store analysis result in DynamoDB. Returns the analysis_id."""
    if not DYNAMODB_ENABLED:
        return ""

    try:
        import boto3
        from decimal import Decimal

        dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
        table = dynamodb.Table(DYNAMODB_TABLE)

        analysis_id = str(uuid.uuid4())
        timestamp = datetime.now(timezone.utc).isoformat()
        date_partition = datetime.now(timezone.utc).strftime("%Y-%m")

        # Flat structure optimized for Athena/Redshift export
        item = {
            "analysis_id": analysis_id,
            "date_partition": date_partition,  # GSI partition key for time-range queries
            "timestamp": timestamp,
            "filename": filename,
            "contract_type": contract_type,
            "analysis_mode": analysis_mode,
            "risk_score": Decimal(str(risk_score)),
            "risk_level": risk_level,
            "total_issues": Decimal(str(total_issues)),
            "flagged_clauses_count": Decimal(str(len(flagged_clauses))),
            "missing_protections_count": Decimal(str(len(missing_protections))),
            "ai_findings_count": Decimal(str(len(ai_findings))) if ai_findings else Decimal("0"),
            "char_count": Decimal(str(char_count)),
            "summary": summary,
            # Detailed findings as JSON strings (for export to S3/Athena)
            "flagged_clauses_json": json.dumps(flagged_clauses) if flagged_clauses else "[]",
            "missing_protections_json": json.dumps(missing_protections) if missing_protections else "[]",
            "ai_findings_json": json.dumps(ai_findings) if ai_findings else "[]",
            # Severity breakdown for quick dashboard aggregation
            "critical_count": Decimal(str(sum(1 for c in (flagged_clauses + missing_protections + (ai_findings or [])) if c.get("severity") == "critical"))),
            "high_count": Decimal(str(sum(1 for c in (flagged_clauses + missing_protections + (ai_findings or [])) if c.get("severity") == "high"))),
            "medium_count": Decimal(str(sum(1 for c in (flagged_clauses + missing_protections + (ai_findings or [])) if c.get("severity") == "medium"))),
            "low_count": Decimal(str(sum(1 for c in (flagged_clauses + missing_protections + (ai_findings or [])) if c.get("severity") == "low"))),
        }

        table.put_item(Item=item)
        return analysis_id

    except Exception as e:
        # Don't fail the analysis if storage fails — just log it
        print(f"[WARN] DynamoDB storage failed: {str(e)}")
        return ""


# ---------------------------------------------------------------------------
# Document parsing utilities
# ---------------------------------------------------------------------------

def _extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract text from PDF bytes using PyPDF2."""
    try:
        from PyPDF2 import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        text_parts = []
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
        return "\n\n".join(text_parts)
    except ImportError:
        return "[ERROR] PyPDF2 not installed. Install with: pip install PyPDF2"
    except Exception as e:
        return f"[ERROR] Failed to parse PDF: {str(e)}"


def _extract_text_from_docx(docx_bytes: bytes) -> str:
    """Extract text from DOCX bytes using python-docx."""
    try:
        from docx import Document
        doc = Document(io.BytesIO(docx_bytes))
        text_parts = []
        for paragraph in doc.paragraphs:
            if paragraph.text.strip():
                text_parts.append(paragraph.text)
        return "\n\n".join(text_parts)
    except ImportError:
        return "[ERROR] python-docx not installed. Install with: pip install python-docx"
    except Exception as e:
        return f"[ERROR] Failed to parse DOCX: {str(e)}"


# ---------------------------------------------------------------------------
# Risk indicator patterns for contract analysis
# ---------------------------------------------------------------------------

RISKY_CLAUSES = {
    "auto_renewal": {
        "patterns": [
            r"auto[-\s]?renew",
            r"automatically\s+renew",
            r"shall\s+renew\s+automatically",
            r"evergreen\s+clause",
        ],
        "severity": "high",
        "description": "Auto-renewal clause detected — contract may renew without explicit consent.",
        "recommendation": "Negotiate explicit renewal opt-in or add a reminder notice period.",
    },
    "unlimited_liability": {
        "patterns": [
            r"unlimited\s+liability",
            r"no\s+cap\s+on\s+liability",
            r"without\s+limitation\s+of\s+liability",
            r"liability\s+shall\s+not\s+be\s+limited",
        ],
        "severity": "critical",
        "description": "No liability cap found — unlimited financial exposure.",
        "recommendation": "Negotiate a liability cap (typically 1-2x annual contract value).",
    },
    "broad_indemnification": {
        "patterns": [
            r"indemnif(?:y|ication)\s+(?:and\s+)?hold\s+harmless.*(?:all|any)\s+claims",
            r"indemnif(?:y|ication).*(?:negligence|willful|gross)",
            r"sole\s+expense.*indemnif",
        ],
        "severity": "high",
        "description": "Broad indemnification clause — may cover counterparty's own negligence.",
        "recommendation": "Limit indemnification to third-party claims arising from your breach only.",
    },
    "non_compete": {
        "patterns": [
            r"non[-\s]?compete",
            r"shall\s+not\s+compete",
            r"restrictive\s+covenant",
            r"exclusivity\s+(?:clause|agreement|provision)",
        ],
        "severity": "medium",
        "description": "Non-compete or exclusivity restriction detected.",
        "recommendation": "Narrow the scope, geography, and duration of any non-compete.",
    },
    "unilateral_termination": {
        "patterns": [
            r"terminate\s+at\s+(?:its?\s+)?sole\s+discretion",
            r"may\s+terminate\s+(?:this\s+agreement\s+)?(?:at\s+any\s+time\s+)?without\s+cause",
            r"terminate\s+without\s+(?:prior\s+)?notice",
        ],
        "severity": "high",
        "description": "Counterparty can terminate without cause or notice.",
        "recommendation": "Add mutual termination rights with a reasonable notice period (30-90 days).",
    },
    "penalty_clause": {
        "patterns": [
            r"liquidated\s+damages",
            r"penalty\s+(?:clause|of|for)",
            r"shall\s+pay.*(?:penalty|fine|fee)\s+of",
            r"late\s+(?:fee|charge|penalty)",
        ],
        "severity": "medium",
        "description": "Penalty or liquidated damages clause found.",
        "recommendation": "Ensure penalties are proportional and capped. Negotiate cure periods.",
    },
    "ip_assignment": {
        "patterns": [
            r"assign(?:s|ment)?\s+(?:all\s+)?(?:intellectual\s+property|ip)\s+rights",
            r"work[-\s]?(?:made[-\s]?)?for[-\s]?hire",
            r"all\s+(?:inventions|works|creations).*(?:belong|vest|assign)",
        ],
        "severity": "high",
        "description": "Broad IP assignment — you may lose ownership of created works.",
        "recommendation": "Retain ownership of pre-existing IP. Limit assignment to deliverables only.",
    },
    "governing_law_foreign": {
        "patterns": [
            r"governed\s+by\s+the\s+laws\s+of\s+(?!.*(?:your|our)\s+(?:state|country|jurisdiction))",
            r"exclusive\s+jurisdiction\s+of.*courts\s+(?:in|of)",
            r"arbitration\s+in\s+(?!.*(?:your|our))",
        ],
        "severity": "low",
        "description": "Governing law or jurisdiction may be in an unfavorable location.",
        "recommendation": "Negotiate for a neutral or local jurisdiction.",
    },
}

MISSING_PROTECTIONS = {
    "no_termination_clause": {
        "check_absent": [r"terminat(?:e|ion)", r"cancel(?:lation)?"],
        "severity": "high",
        "description": "No termination clause found — you may be locked in indefinitely.",
        "recommendation": "Add termination for convenience with 30-60 day notice.",
    },
    "no_liability_cap": {
        "check_absent": [r"(?:limit|cap)\s+(?:of|on)\s+liability", r"liability.*(?:shall|will)\s+not\s+exceed", r"aggregate\s+liability"],
        "severity": "critical",
        "description": "No liability cap specified — potential unlimited exposure.",
        "recommendation": "Add a mutual liability cap (e.g., 12 months of fees paid).",
    },
    "no_data_protection": {
        "check_absent": [r"data\s+protect(?:ion)?", r"personal\s+data", r"gdpr", r"privacy", r"confidential\s+information"],
        "severity": "high",
        "description": "No data protection or confidentiality provisions found.",
        "recommendation": "Add data protection clause aligned with applicable regulations (GDPR, CCPA).",
    },
    "no_sla": {
        "check_absent": [r"service\s+level", r"\bsla\b", r"uptime", r"availability\s+(?:guarantee|target)"],
        "severity": "medium",
        "description": "No SLA or service level commitment found.",
        "recommendation": "Define measurable SLAs with remedies for non-compliance.",
    },
    "no_dispute_resolution": {
        "check_absent": [r"dispute\s+resolution", r"arbitrat(?:ion|e)", r"mediat(?:ion|e)"],
        "severity": "low",
        "description": "No dispute resolution mechanism specified.",
        "recommendation": "Add escalation path: negotiation → mediation → arbitration.",
    },
}


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def summarize_text(text: str) -> str:
    """Generate a concise business summary of provided text."""
    sentences = [sentence.strip() for sentence in text.replace("\n", " ").split(".") if sentence.strip()]
    summary = " ".join(sentences[:2])
    return summary if summary else text


@mcp.tool()
def parse_document(content: str, filename: str, encoding: str = "base64") -> str:
    """Parse a document file (PDF, DOCX, or TXT) and extract its text content.

    Args:
        content: The file content. For binary files (PDF, DOCX), provide base64-encoded string.
                 For plain text files, provide the raw text directly with encoding='text'.
        filename: Original filename with extension (e.g., 'contract.pdf', 'agreement.docx').
        encoding: How the content is encoded — 'base64' for binary files, 'text' for plain text.

    Returns:
        JSON string with extracted_text, filename, page_count (for PDF), and status.
    """
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    # Plain text input
    if encoding == "text" or extension in ("txt", "text", "md"):
        return json.dumps({
            "status": "success",
            "filename": filename,
            "format": "text",
            "char_count": len(content),
            "extracted_text": content,
        })

    # Decode base64 for binary formats
    try:
        file_bytes = base64.b64decode(content)
    except Exception as e:
        return json.dumps({
            "status": "error",
            "filename": filename,
            "error": f"Failed to decode base64 content: {str(e)}",
        })

    # PDF
    if extension == "pdf":
        extracted = _extract_text_from_pdf(file_bytes)
        if extracted.startswith("[ERROR]"):
            return json.dumps({"status": "error", "filename": filename, "error": extracted})
        return json.dumps({
            "status": "success",
            "filename": filename,
            "format": "pdf",
            "char_count": len(extracted),
            "extracted_text": extracted,
        })

    # DOCX
    if extension in ("docx", "doc"):
        extracted = _extract_text_from_docx(file_bytes)
        if extracted.startswith("[ERROR]"):
            return json.dumps({"status": "error", "filename": filename, "error": extracted})
        return json.dumps({
            "status": "success",
            "filename": filename,
            "format": "docx",
            "char_count": len(extracted),
            "extracted_text": extracted,
        })

    # Unsupported format — try as text
    try:
        text = file_bytes.decode("utf-8")
        return json.dumps({
            "status": "success",
            "filename": filename,
            "format": extension or "unknown",
            "char_count": len(text),
            "extracted_text": text,
        })
    except UnicodeDecodeError:
        return json.dumps({
            "status": "error",
            "filename": filename,
            "error": f"Unsupported file format: .{extension}. Supported: pdf, docx, txt.",
        })


@mcp.tool()
def analyze_contract_risk(contract_text: str, contract_type: str = "general") -> str:
    """Analyze contract text for risk indicators, unfavorable clauses, and missing protections.

    Args:
        contract_text: The full or partial contract text to analyze.
        contract_type: Type of contract — general, vendor, saas, nda, employment, or lease.

    Returns:
        JSON string with risk_score (0-100), risk_level, flagged_clauses,
        missing_protections, and summary recommendations.
    """
    result = _run_rule_analysis(contract_text, contract_type)

    # Store in DynamoDB
    analysis_id = _store_analysis_result(
        filename="direct-text-input",
        contract_type=contract_type,
        analysis_mode="rule-based",
        risk_score=result["risk_score"],
        risk_level=result["risk_level"],
        total_issues=result["total_issues"],
        flagged_clauses=result["flagged_clauses"],
        missing_protections=result["missing_protections"],
        char_count=len(contract_text),
        summary=result["summary"],
    )
    if analysis_id:
        result["analysis_id"] = analysis_id

    return json.dumps(result, indent=2)


def _run_rule_analysis(contract_text: str, contract_type: str = "general") -> dict:
    """Internal rule-based analysis logic — does NOT store to DynamoDB."""
    contract_lower = contract_text.lower()
    flagged = []
    missing = []

    # Check for risky clauses
    for clause_id, clause_info in RISKY_CLAUSES.items():
        for pattern in clause_info["patterns"]:
            if re.search(pattern, contract_lower):
                flagged.append({
                    "clause_id": clause_id,
                    "severity": clause_info["severity"],
                    "description": clause_info["description"],
                    "recommendation": clause_info["recommendation"],
                })
                break  # One match per clause category is enough

    # Check for missing protections
    for protection_id, protection_info in MISSING_PROTECTIONS.items():
        found = any(
            re.search(pattern, contract_lower)
            for pattern in protection_info["check_absent"]
        )
        if not found:
            missing.append({
                "protection_id": protection_id,
                "severity": protection_info["severity"],
                "description": protection_info["description"],
                "recommendation": protection_info["recommendation"],
            })

    # Calculate risk score
    severity_weights = {"critical": 25, "high": 15, "medium": 8, "low": 3}
    total_risk = sum(severity_weights.get(f["severity"], 5) for f in flagged)
    total_risk += sum(severity_weights.get(m["severity"], 5) for m in missing)
    risk_score = min(total_risk, 100)

    # Determine risk level
    if risk_score >= 70:
        risk_level = "critical"
    elif risk_score >= 45:
        risk_level = "high"
    elif risk_score >= 20:
        risk_level = "medium"
    else:
        risk_level = "low"

    result = {
        "risk_score": risk_score,
        "risk_level": risk_level,
        "contract_type": contract_type,
        "flagged_clauses": flagged,
        "missing_protections": missing,
        "total_issues": len(flagged) + len(missing),
        "summary": (
            f"Contract has {len(flagged)} risky clause(s) and {len(missing)} missing protection(s). "
            f"Overall risk: {risk_level} ({risk_score}/100)."
        ),
    }

    return result


@mcp.tool()
def format_customer_response(customer_name: str, subject: str, details: str) -> str:
    """Create a professional customer response message."""
    return (
        f"Hello {customer_name},\n\n"
        f"Thank you for reaching out about {subject}. "
        f"Here is the current status: {details}. "
        "Please let us know if you need any additional support.\n\n"
        "Best regards,\nYour support team"
    )


@mcp.tool()
def deep_analyze_contract(contract_text: str, contract_type: str = "general") -> str:
    """Perform deep AI-powered contract risk analysis using Amazon Nova Pro.

    Combines rule-based detection with LLM reasoning for comprehensive analysis.
    The model identifies risks that pattern matching might miss, including:
    - Subtle unfavorable language and implications
    - Context-dependent risk factors
    - Industry-specific concerns
    - Ambiguous clauses that could be interpreted unfavorably

    Args:
        contract_text: The full or partial contract text to analyze.
        contract_type: Type of contract — general, vendor, saas, nda, employment, or lease.

    Returns:
        JSON string with combined rule-based and AI analysis including risk_score,
        risk_level, rule_based_findings, ai_findings, and recommendations.
    """
    import boto3

    # Step 1: Run rule-based analysis first (fast, deterministic)
    rule_result = _run_rule_analysis(contract_text, contract_type)

    # Step 2: Call Nova Pro for deep analysis
    prompt = f"""You are a contract risk analyst. Analyze the following {contract_type} contract for risks.

Focus on:
1. Unfavorable clauses (even if subtly worded)
2. Missing protections that should be present
3. Ambiguous language that could be exploited
4. Financial exposure and liability concerns
5. Termination and renewal traps
6. IP and data ownership issues
7. Compliance gaps

Contract text:
---
{contract_text[:8000]}
---

Respond in JSON format only (no markdown, no explanation outside JSON):
{{
    "ai_risk_score": <0-100>,
    "ai_risk_level": "<low|medium|high|critical>",
    "findings": [
        {{
            "category": "<category>",
            "severity": "<low|medium|high|critical>",
            "description": "<what the risk is>",
            "clause_excerpt": "<relevant text from contract>",
            "recommendation": "<what to do about it>"
        }}
    ],
    "overall_assessment": "<2-3 sentence summary>",
    "negotiation_priorities": ["<top priority 1>", "<top priority 2>", "<top priority 3>"]
}}"""

    try:
        client = boto3.client("bedrock-runtime", region_name=AWS_REGION)

        response = client.invoke_model(
            modelId=MODEL_ID,
            contentType="application/json",
            accept="application/json",
            body=json.dumps({
                "messages": [{"role": "user", "content": [{"text": prompt}]}],
                "inferenceConfig": {
                    "temperature": 0.1,
                    "maxTokens": 4096,
                },
            }),
        )

        response_body = json.loads(response["body"].read())
        ai_text = response_body["output"]["message"]["content"][0]["text"]

        # Parse AI response — handle potential markdown wrapping
        ai_text_clean = ai_text.strip()
        if ai_text_clean.startswith("```"):
            ai_text_clean = "\n".join(ai_text_clean.split("\n")[1:-1])
        ai_analysis = json.loads(ai_text_clean)

    except Exception as e:
        # If Bedrock call fails, return rule-based results with error note
        rule_result["ai_analysis"] = {"error": f"AI analysis unavailable: {str(e)}"}
        rule_result["analysis_mode"] = "rule-based-only"
        return json.dumps(rule_result, indent=2)

    # Step 3: Combine results
    ai_score = ai_analysis.get("ai_risk_score", 0)
    rule_score = rule_result["risk_score"]

    # Weighted combination: 40% rules + 60% AI (AI catches more nuance)
    combined_score = min(int(rule_score * 0.4 + ai_score * 0.6), 100)

    if combined_score >= 70:
        combined_level = "critical"
    elif combined_score >= 45:
        combined_level = "high"
    elif combined_score >= 20:
        combined_level = "medium"
    else:
        combined_level = "low"

    combined_result = {
        "risk_score": combined_score,
        "risk_level": combined_level,
        "analysis_mode": "hybrid",
        "contract_type": contract_type,
        "rule_based": {
            "score": rule_score,
            "flagged_clauses": rule_result["flagged_clauses"],
            "missing_protections": rule_result["missing_protections"],
        },
        "ai_analysis": {
            "score": ai_score,
            "findings": ai_analysis.get("findings", []),
            "overall_assessment": ai_analysis.get("overall_assessment", ""),
            "negotiation_priorities": ai_analysis.get("negotiation_priorities", []),
        },
        "total_issues": (
            len(rule_result["flagged_clauses"])
            + len(rule_result["missing_protections"])
            + len(ai_analysis.get("findings", []))
        ),
        "summary": (
            f"Hybrid analysis complete. Rule-based: {rule_score}/100, "
            f"AI: {ai_score}/100, Combined: {combined_score}/100 ({combined_level}). "
            f"Found {len(ai_analysis.get('findings', []))} AI-detected risks "
            f"plus {len(rule_result['flagged_clauses'])} pattern-matched clauses."
        ),
    }

    # Store in DynamoDB
    analysis_id = _store_analysis_result(
        filename="direct-text-input",
        contract_type=contract_type,
        analysis_mode="hybrid",
        risk_score=combined_score,
        risk_level=combined_level,
        total_issues=combined_result["total_issues"],
        flagged_clauses=rule_result["flagged_clauses"],
        missing_protections=rule_result["missing_protections"],
        ai_findings=ai_analysis.get("findings", []),
        char_count=len(contract_text),
        summary=combined_result["summary"],
    )
    if analysis_id:
        combined_result["analysis_id"] = analysis_id

    return json.dumps(combined_result, indent=2)


if __name__ == "__main__":
    import uvicorn
    import secrets
    import time
    from collections import defaultdict
    from starlette.responses import Response, JSONResponse
    from starlette.types import Receive, Scope, Send

    # -----------------------------------------------------------------------
    # Security Configuration
    # -----------------------------------------------------------------------

    # API Key — set via environment variable, or generates a random one on startup
    API_KEY = os.environ.get("API_KEY", "")
    if not API_KEY:
        API_KEY = secrets.token_urlsafe(32)
        print(f"[SECURITY] No API_KEY env var set. Generated key: {API_KEY}")
        print(f"[SECURITY] Set API_KEY environment variable to use a fixed key.")

    # Allowed CORS origins — restrict to your actual UI domain
    ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", "").split(",")
    if not ALLOWED_ORIGINS or ALLOWED_ORIGINS == [""]:
        ALLOWED_ORIGINS = [
            "http://contract-analyzer-ui-715840489033.s3-website.eu-north-1.amazonaws.com",
            "http://localhost:3000",
            "http://localhost:8080",
            "http://127.0.0.1:5500",
        ]

    # Rate limiting: max requests per IP per minute
    RATE_LIMIT = int(os.environ.get("RATE_LIMIT", "30"))
    _request_counts: dict = defaultdict(list)

    def _check_rate_limit(client_ip: str) -> bool:
        """Returns True if request is allowed, False if rate limited."""
        now = time.time()
        window = 60  # 1 minute window
        # Clean old entries
        _request_counts[client_ip] = [
            t for t in _request_counts[client_ip] if now - t < window
        ]
        if len(_request_counts[client_ip]) >= RATE_LIMIT:
            return False
        _request_counts[client_ip].append(now)
        return True

    def _get_client_ip(scope: "Scope") -> str:
        """Extract client IP from ASGI scope."""
        client = scope.get("client")
        if client:
            return client[0]
        return "unknown"

    def _get_cors_origin(request_origin: str) -> str:
        """Return the origin if allowed, empty string otherwise."""
        if not request_origin:
            return ""
        for allowed in ALLOWED_ORIGINS:
            if request_origin == allowed.strip():
                return request_origin
        return ""

    def _get_header(scope: "Scope", name: str) -> str:
        """Extract a header value from ASGI scope."""
        name_lower = name.lower().encode()
        for header_name, header_value in scope.get("headers", []):
            if header_name == name_lower:
                return header_value.decode()
        return ""

    # -----------------------------------------------------------------------
    # ASGI Application with Security
    # -----------------------------------------------------------------------

    mcp_asgi = mcp.streamable_http_app()

    async def app(scope: Scope, receive: Receive, send: Send):
        """Secured ASGI app with CORS, API key auth, and rate limiting."""
        if scope["type"] == "lifespan":
            await mcp_asgi(scope, receive, send)
            return

        if scope["type"] != "http":
            await mcp_asgi(scope, receive, send)
            return

        request_origin = _get_header(scope, "origin")
        cors_origin = _get_cors_origin(request_origin)

        # Handle CORS preflight
        if scope["method"] == "OPTIONS":
            if not cors_origin and request_origin:
                # Origin not allowed
                resp = JSONResponse(
                    {"error": "Origin not allowed"},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

            resp = Response(
                content="",
                status_code=204,
                headers={
                    "access-control-allow-origin": cors_origin or "*",
                    "access-control-allow-methods": "GET, POST, DELETE, OPTIONS",
                    "access-control-allow-headers": "Content-Type, Accept, X-API-Key, Authorization",
                    "access-control-max-age": "86400",
                },
            )
            await resp(scope, receive, send)
            return

        # Rate limiting
        client_ip = _get_client_ip(scope)
        if not _check_rate_limit(client_ip):
            resp = JSONResponse(
                {"error": "Rate limit exceeded. Max 30 requests per minute."},
                status_code=429,
                headers={"Retry-After": "60"},
            )
            await resp(scope, receive, send)
            return

        # API Key authentication (skip for health-check GETs)
        if scope["method"] == "POST":
            api_key_header = _get_header(scope, "x-api-key")
            auth_header = _get_header(scope, "authorization")
            provided_key = api_key_header or auth_header.replace("Bearer ", "")

            if provided_key != API_KEY:
                resp = JSONResponse(
                    {"error": "Unauthorized. Provide valid API key via X-API-Key header."},
                    status_code=401,
                    headers={
                        "access-control-allow-origin": cors_origin or "*",
                        "www-authenticate": "ApiKey",
                    },
                )
                await resp(scope, receive, send)
                return

        # Inject CORS and security headers into all responses
        async def secure_send(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                origin_value = (cors_origin or "*").encode()
                headers.append((b"access-control-allow-origin", origin_value))
                headers.append((b"access-control-expose-headers", b"*"))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"x-frame-options", b"DENY"))
                headers.append((b"x-request-id", secrets.token_hex(8).encode()))
                message = {**message, "headers": headers}
            await send(message)

        await mcp_asgi(scope, receive, secure_send)

    print(f"[CONFIG] CORS allowed origins: {ALLOWED_ORIGINS}")
    print(f"[CONFIG] Rate limit: {RATE_LIMIT} req/min per IP")
    print(f"[CONFIG] API Key auth: enabled (key length: {len(API_KEY)} chars)")
    uvicorn.run(app, host="0.0.0.0", port=8000)
