# Design Document: DocuSign Integration

## Overview

This design describes a standalone, optional DocuSign Connect webhook integration for the Contract Risk Analyzer platform. When an envelope is completed in DocuSign (all parties have signed), a webhook notification triggers an automated pipeline: HMAC verification → JWT authentication → document download → MCP risk analysis → DynamoDB storage → SES email notification.

The integration is packaged as an independent CloudFormation stack (`docusign_integration_stack.yaml`) with no dependencies on or modifications to existing infrastructure. All DocuSign credentials are parameterized for multi-tenant deployment.

### Key Design Decisions

1. **Standalone stack**: Zero coupling to existing stacks — references DynamoDB table and MCP endpoint by parameter value, never by CloudFormation import/export.
2. **PyJWT + cryptography bundled in zip**: RS256 JWT signing requires RSA key handling not available in Python stdlib. Including `PyJWT==2.8.0` and `cryptography` in the Lambda zip (~15MB) is the most reliable approach.
3. **API Gateway REST API (not HTTP API)**: REST API supports custom method responses for HTTP 405, Lambda proxy integration with full header forwarding, and fine-grained resource policies.
4. **Single Lambda function**: One function handles the full pipeline (verify → auth → download → analyze → store → notify) to minimize cold starts and simplify the deployment surface.
5. **Retriable vs non-retriable error distinction**: Connection failures (MCP/DocuSign timeouts) raise exceptions for Lambda retry. Business errors (parse failures, DynamoDB write errors) are logged and processing continues.

## Architecture

```mermaid
sequenceDiagram
    participant DS as DocuSign Connect
    participant APIGW as API Gateway<br/>/webhook/docusign
    participant Lambda as Webhook Lambda
    participant DocAPI as DocuSign REST API
    participant MCP as MCP Server (EKS)
    participant DDB as DynamoDB
    participant SES as SES (Email)

    DS->>APIGW: POST /prod/webhook/docusign<br/>(X-DocuSign-Signature-1 header)
    APIGW->>Lambda: Lambda Proxy Integration<br/>(full body + headers)
    
    Lambda->>Lambda: 1. Verify HMAC-SHA256 signature
    alt Signature invalid
        Lambda-->>APIGW: 401 Unauthorized
    end
    
    Lambda->>Lambda: 2. Parse payload, check event type
    alt Not envelope-completed
        Lambda-->>APIGW: 200 OK (ignored)
    end
    
    Lambda->>DocAPI: 3. POST /oauth/token (JWT grant)
    DocAPI-->>Lambda: access_token
    
    loop For each document in envelope
        Lambda->>DocAPI: 4. GET /documents/{docId}
        DocAPI-->>Lambda: PDF binary
        Lambda->>MCP: 5. parse_document (base64 PDF)
        MCP-->>Lambda: extracted_text
        Lambda->>MCP: 6. analyze_contract_risk
        MCP-->>Lambda: risk_analysis result
        Lambda->>DDB: 7. PutItem (envelope_id + doc_id)
    end
    
    Lambda->>SES: 8. Send notification email
    Lambda-->>APIGW: 200 OK
```

### Infrastructure Diagram

```mermaid
graph TB
    subgraph "DocuSign Integration Stack (standalone)"
        APIGW[API Gateway REST API<br/>Stage: prod]
        LF[Lambda Function<br/>contract-analyzer-docusign-prod<br/>512MB / 120s timeout]
        IAM[IAM Role<br/>Least-privilege]
        DLQ[SQS Dead Letter Queue<br/>contract-analyzer-docusign-dlq]
        CWL[CloudWatch Log Group<br/>14 day retention]
    end
    
    subgraph "External (parameterized references)"
        DDB[(DynamoDB<br/>contract-risk-analyses)]
        MCP[MCP Server<br/>EKS Load Balancer]
        SES[SES<br/>cloudageglobal.com]
    end
    
    subgraph "External (DocuSign)"
        DSConnect[DocuSign Connect]
        DSApi[DocuSign REST API]
    end
    
    DSConnect -->|POST webhook| APIGW
    APIGW -->|Proxy integration| LF
    LF -->|JWT auth + download| DSApi
    LF -->|parse + analyze| MCP
    LF -->|PutItem| DDB
    LF -->|SendEmail| SES
    LF -.->|On failure| DLQ
    LF -.->|Logs| CWL
    IAM -.->|Attached to| LF
```

## Components and Interfaces

### 1. CloudFormation Template (`docusign_integration_stack.yaml`)

**Parameters:**

| Parameter | Type | NoEcho | Default | Description |
|-----------|------|--------|---------|-------------|
| `DocuSignIntegrationKey` | String | No | — | DocuSign app client ID (Integration Key) |
| `DocuSignUserId` | String | No | — | DocuSign user GUID for JWT subject |
| `DocuSignAccountId` | String | No | — | DocuSign API account ID |
| `DocuSignBaseUri` | String | No | `https://na4.docusign.net` | DocuSign account base URI |
| `DocuSignHmacKey` | String | Yes | — | HMAC shared secret for webhook verification |
| `DocuSignRsaPrivateKey` | String | Yes | — | PEM-encoded RSA private key for JWT signing |
| `DocuSignOAuthEndpoint` | String | No | `https://account.docusign.com` | OAuth token endpoint base (production) |
| `McpEndpoint` | String | No | `http://aeaac719...elb.amazonaws.com:8000/mcp` | MCP server URL |
| `McpApiKey` | String | Yes | — | MCP server API key |
| `DynamoDbTableName` | String | No | `contract-risk-analyses` | DynamoDB table name |
| `NotificationEmail` | String | No | — | Email for risk notifications |
| `SenderEmail` | String | No | `contracts@cloudageglobal.com` | SES sender address |

**Resources provisioned:**
- `AWS::ApiGateway::RestApi` + Resource + Method + Deployment + Stage
- `AWS::Lambda::Function` (placeholder code, updated via zip deploy)
- `AWS::IAM::Role` (least-privilege)
- `AWS::SQS::Queue` (dead-letter queue)
- `AWS::Logs::LogGroup` (14-day retention)
- `AWS::Lambda::Permission` (API Gateway invoke)

**Outputs:**
- `WebhookUrl` — Full URL: `https://{api-id}.execute-api.eu-north-1.amazonaws.com/prod/webhook/docusign`
- `LambdaFunctionArn` — Lambda ARN
- `DeadLetterQueueUrl` — DLQ URL

### 2. Lambda Function (`docusign_integration/lambda_handler.py`)

**Responsibilities:**
1. HMAC-SHA256 signature verification
2. Webhook payload parsing
3. JWT authentication with DocuSign
4. Document download from DocuSign API
5. MCP risk analysis pipeline (parse_document + analyze_contract_risk)
6. DynamoDB result storage
7. SES email notification

**Module structure:**

```
docusign_integration/
├── lambda_handler.py          # Main handler + orchestration
├── hmac_verify.py             # HMAC signature verification
├── docusign_auth.py           # JWT construction + token exchange
├── docusign_api.py            # Document download client
├── mcp_client.py              # MCP tool invocation (SSE parsing)
├── dynamo_store.py            # DynamoDB write operations
├── email_notify.py            # SES notification formatting + sending
├── requirements.txt           # PyJWT, cryptography
└── package.sh                 # Build zip with dependencies
```

### 3. API Gateway Configuration

- **Type**: REST API (regional)
- **Resource path**: `/webhook/docusign`
- **Method**: POST only (with Lambda proxy integration)
- **405 response**: Mock integration on ANY method (excluding POST)
- **Stage**: `prod`
- **No API key required** (authenticity via HMAC)
- **No resource policy IP restrictions** (DocuSign uses rotating IPs)

### 4. HMAC Verification Module (`hmac_verify.py`)

```python
import hmac
import hashlib
import base64

def verify_hmac_signature(body: bytes, signature_header: str, hmac_key: str) -> bool:
    """
    Verify DocuSign HMAC-SHA256 signature.
    
    Uses hmac.compare_digest for constant-time comparison
    to prevent timing attacks.
    """
    key_bytes = hmac_key.encode('utf-8')
    computed = hmac.new(key_bytes, body, hashlib.sha256).digest()
    computed_b64 = base64.b64encode(computed).decode('utf-8')
    return hmac.compare_digest(computed_b64, signature_header)
```

### 5. JWT Authentication Module (`docusign_auth.py`)

**Approach**: Bundle `PyJWT==2.8.0` + `cryptography` in the Lambda zip.

**JWT assertion claims:**
- `iss`: Integration Key (client_id)
- `sub`: DocuSign User ID
- `aud`: DocuSign OAuth endpoint (e.g., `account.docusign.com`)
- `iat`: Current UTC timestamp
- `exp`: Current UTC + 3600 seconds (1 hour)
- `scope`: `signature impersonation`

**Token exchange:**
- POST to `{oauth_endpoint}/oauth/token`
- Body: `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer&assertion={jwt}`
- Content-Type: `application/x-www-form-urlencoded`
- Response: `{ "access_token": "...", "token_type": "Bearer", "expires_in": 3600 }`

**Caching**: Token stored in module-level variable for the Lambda invocation lifetime. Not cached across invocations (cold start gets a fresh token).

### 6. MCP Client Module (`mcp_client.py`)

Follows the same pattern as `email_ingestion/lambda_handler.py`:
- JSON-RPC 2.0 format
- Headers: `Content-Type: application/json`, `Accept: application/json, text/event-stream`, `X-API-Key: {key}`
- SSE response parsing (split on `\n`, find `data:` prefix lines)
- 60-second timeout
- `McpConnectionError` exception for retriable failures

### 7. Email Notification Format

**Subject**: `[Contract Risk] Envelope {envelope_id} - {highest_risk_level} Risk`

**Body**:
```
DocuSign Contract Risk Analysis Report
========================================
Envelope ID: {envelope_id}
Documents analyzed: {count}
Highest risk level: {level}
Analyzed at: {iso_timestamp}

--- Document 1: {document_name} ---
  Risk Score: {score}/100
  Risk Level: {level}
  Total Issues: {count}
  Flagged Clauses ({count}):
    [HIGH] {description}
    [MEDIUM] {description}
  Missing Protections ({count}):
    [HIGH] {description}
  Summary: {text}

---
This report was auto-generated by Contract Risk Analyzer (DocuSign Integration).
```

## Data Models

### DynamoDB Item Schema

| Attribute | Type | Key | Description |
|-----------|------|-----|-------------|
| `envelope_id` | String | Partition Key | DocuSign envelope GUID |
| `document_id` | String | Sort Key | DocuSign document ID (e.g., "1", "2") |
| `document_name` | String | — | Original document filename |
| `risk_score` | Number | — | Risk score 0-100 |
| `risk_level` | String | — | `low`, `medium`, `high`, `critical` |
| `total_issues` | Number | — | Count of all flagged issues |
| `flagged_clauses` | List | — | List of `{severity, description, clause_text}` |
| `missing_protections` | List | — | List of `{severity, description}` |
| `summary` | String | — | AI-generated risk summary |
| `source` | String | — | Always `"docusign"` |
| `analyzed_at` | String | — | ISO 8601 timestamp |
| `envelope_status` | String | — | Always `"completed"` for this integration |
| `sender_name` | String | — | Envelope sender name from webhook payload |
| `sender_email` | String | — | Envelope sender email from webhook payload |

### DocuSign Connect Webhook Payload (envelope-completed, v2.1 JSON)

```json
{
  "event": "envelope-completed",
  "apiVersion": "v2.1",
  "uri": "/restapi/v2.1/accounts/{accountId}/envelopes/{envelopeId}",
  "retryCount": 0,
  "configurationId": 12345,
  "generatedDateTime": "2024-01-15T10:30:00.000Z",
  "data": {
    "accountId": "b91e2a70-79ce-4d3a-86aa-d10b0adec5eb",
    "userId": "acc846c6-6ed7-49ce-b6dd-6646c62cd3f0",
    "envelopeId": "abc12345-def6-7890-abcd-ef1234567890",
    "envelopeSummary": {
      "status": "completed",
      "emailSubject": "Please sign: Service Agreement",
      "sender": {
        "userName": "John Doe",
        "email": "john@example.com"
      },
      "envelopeDocuments": [
        {
          "documentId": "1",
          "name": "Service_Agreement.pdf",
          "type": "content"
        },
        {
          "documentId": "2",
          "name": "NDA_Appendix.pdf",
          "type": "content"
        }
      ]
    }
  }
}
```

### Lambda Environment Variables

| Variable | Source Parameter | Description |
|----------|-----------------|-------------|
| `DOCUSIGN_INTEGRATION_KEY` | `DocuSignIntegrationKey` | JWT issuer / client_id |
| `DOCUSIGN_USER_ID` | `DocuSignUserId` | JWT subject |
| `DOCUSIGN_ACCOUNT_ID` | `DocuSignAccountId` | API path segment |
| `DOCUSIGN_BASE_URI` | `DocuSignBaseUri` | REST API base URL |
| `DOCUSIGN_HMAC_KEY` | `DocuSignHmacKey` | HMAC verification secret |
| `DOCUSIGN_RSA_PRIVATE_KEY` | `DocuSignRsaPrivateKey` | PEM key for JWT signing |
| `DOCUSIGN_OAUTH_ENDPOINT` | `DocuSignOAuthEndpoint` | OAuth token URL base |
| `MCP_ENDPOINT` | `McpEndpoint` | MCP server URL |
| `MCP_API_KEY` | `McpApiKey` | MCP authentication key |
| `DYNAMODB_TABLE` | `DynamoDbTableName` | Target DynamoDB table |
| `NOTIFICATION_EMAIL` | `NotificationEmail` | Risk alert recipient |
| `SENDER_EMAIL` | `SenderEmail` | SES from address |



## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: HMAC signature verification correctness

*For any* random byte payload and any HMAC key, computing HMAC-SHA256 of the payload with that key and base64-encoding the result SHALL produce a signature that the verification function accepts; and *for any* payload paired with a signature computed from a different key or a different payload, the verification function SHALL reject it.

**Validates: Requirements 2.2, 2.3, 2.4**

### Property 2: Non-completed events are ignored

*For any* webhook payload where the event type is not `envelope-completed` (e.g., `envelope-sent`, `envelope-delivered`, `recipient-completed`, or any arbitrary string), the handler SHALL return HTTP 200 without invoking the document download, MCP analysis, DynamoDB write, or email notification steps.

**Validates: Requirements 3.3**

### Property 3: Webhook payload parsing extracts envelope and documents

*For any* valid webhook JSON payload containing an envelope ID and a list of N documents (where N ≥ 0), the parsing function SHALL extract the exact envelope ID string and a list of exactly N document entries, each with the correct document ID and document name.

**Validates: Requirements 3.1, 3.4**

### Property 4: JWT assertion contains correct claims

*For any* valid integration key, user ID, and OAuth endpoint, the constructed JWT assertion SHALL contain: `iss` equal to the integration key, `sub` equal to the user ID, `aud` equal to the OAuth endpoint hostname, `scope` equal to `signature impersonation`, `iat` as a Unix timestamp not in the future, and `exp` as a Unix timestamp exactly 3600 seconds after `iat`.

**Validates: Requirements 4.1**

### Property 5: JWT signing round-trip

*For any* valid RSA key pair (2048-bit or larger), signing a JWT assertion with the private key using RS256 SHALL produce a token that is verifiable with the corresponding public key, and the decoded payload SHALL match the original claims.

**Validates: Requirements 4.2**

### Property 6: DocuSign API URL construction

*For any* valid base URI (with or without trailing slash), account ID, envelope ID, and document ID, the URL construction function SHALL produce a URL matching the pattern `{base_uri}/restapi/v2.1/accounts/{account_id}/envelopes/{envelope_id}/documents/{document_id}` with no double slashes between path segments.

**Validates: Requirements 5.2**

### Property 7: SSE response parsing

*For any* valid JSON-RPC 2.0 result object, when wrapped in SSE format (`event: message\ndata: {json}\n\n`), the SSE parser SHALL extract and return the original JSON-RPC result object unchanged. When the response is plain JSON (not SSE-wrapped), the parser SHALL return it directly.

**Validates: Requirements 6.4**

### Property 8: DynamoDB item construction

*For any* analysis result containing an envelope ID, document ID, document name, risk score (0-100), risk level, total issues count, flagged clauses list, missing protections list, and summary text, the DynamoDB item construction function SHALL produce an item with `envelope_id` as partition key, `document_id` as sort key, and all remaining fields present with correct values plus `source` set to `"docusign"` and `analyzed_at` as a valid ISO 8601 timestamp.

**Validates: Requirements 7.1, 7.2**

### Property 9: Email notification composition

*For any* set of 1 or more document analysis results with varying risk levels, the notification composer SHALL produce: (a) a subject line matching `[Contract Risk] Envelope {envelope_id} - {highest_risk_level} Risk` where `highest_risk_level` is the maximum risk level among all documents, and (b) a body containing the envelope ID, total document count, and for each document the risk score, risk level, total issues count, and summary.

**Validates: Requirements 8.1, 8.3**

### Property 10: Retriable error classification

*For any* exception of type connection timeout, socket timeout, DNS resolution failure, or HTTP 5xx response from DocuSign API or MCP endpoint, the error handler SHALL raise an exception (signaling retry). *For any* exception of type HTTP 4xx from DocuSign (per-document), DynamoDB write failure, SES send failure, or MCP parse error, the error handler SHALL log the error and continue processing without raising.

**Validates: Requirements 9.3, 5.4, 6.5, 6.6, 7.3, 8.4**

## Error Handling

### Error Classification

| Error Type | Retriable? | Behavior |
|-----------|-----------|----------|
| HMAC verification failure | No | Return 401 immediately |
| Invalid JSON payload | No | Return 400 immediately |
| Non-completed event type | No | Return 200 (not an error) |
| DocuSign OAuth failure (HTTP 4xx) | No | Log + raise (likely config issue, won't self-resolve) |
| DocuSign OAuth timeout | Yes | Raise exception → Lambda retry |
| DocuSign document download 4xx | No | Log error for that document, continue with others |
| DocuSign document download 5xx/timeout | Yes | Raise exception → Lambda retry |
| MCP connection timeout/DNS failure | Yes | Raise exception → Lambda retry |
| MCP HTTP error (non-connection) | No | Log error for that document, continue |
| MCP parse_document returns error | No | Record error, continue with next document |
| DynamoDB PutItem failure | No | Log error, continue (non-fatal) |
| SES SendEmail failure | No | Log error, continue (non-fatal) |

### Retry Strategy

- **Lambda service retry**: The Lambda service automatically retries on uncaught exceptions (asynchronous invocation retries twice).
- **Dead-letter queue**: After retries exhausted, the failed invocation record goes to the SQS DLQ for manual investigation.
- **Idempotency**: DynamoDB PutItem with the same composite key (envelope_id + document_id) is naturally idempotent — re-processing overwrites with identical data.

### Error Response Codes

| Condition | HTTP Status | Body |
|-----------|------------|------|
| HMAC signature missing/invalid | 401 | `{"error": "Unauthorized"}` |
| Malformed JSON body | 400 | `{"error": "Invalid payload"}` |
| Non-completed event (ignored) | 200 | `{"status": "ignored", "event": "{type}"}` |
| Processing success | 200 | `{"status": "processed", "envelope_id": "...", "documents": N}` |
| Partial success (some docs failed) | 200 | `{"status": "partial", "envelope_id": "...", "processed": M, "failed": N}` |

### Structured Logging

All log entries are JSON with these base fields:
```json
{
  "level": "INFO|WARN|ERROR",
  "timestamp": "ISO 8601",
  "envelope_id": "...",
  "event_type": "...",
  "processing_status": "success|partial|failure",
  "documents_processed": 0,
  "error_type": "...",
  "error_detail": "..."
}
```

## Testing Strategy

### Property-Based Testing

**Library**: `hypothesis` (Python) — well-suited for generating structured inputs.

**Configuration**: Minimum 100 iterations per property test. Each test references its design property.

**Tag format**: `# Feature: docusign-integration, Property {N}: {title}`

Property tests target the pure-function modules:
- `hmac_verify.py` — HMAC computation and comparison (Properties 1)
- `docusign_auth.py` — JWT construction and signing (Properties 4, 5)
- `docusign_api.py` — URL construction (Property 6)
- `mcp_client.py` — SSE parsing (Property 7)
- `dynamo_store.py` — Item construction (Property 8)
- `email_notify.py` — Notification composition (Property 9)
- `lambda_handler.py` — Payload parsing, event routing, error classification (Properties 2, 3, 10)

### Unit Tests (Example-Based)

Unit tests cover specific scenarios and edge cases not well-suited to property testing:
- Header extraction from Lambda proxy event
- Constant-time comparison usage verification
- Token caching across multiple documents
- OAuth error response handling
- Document download error → continue behavior
- DynamoDB/SES failure → continue behavior
- Structured log output format

### Integration Tests

Integration tests verify end-to-end behavior with mocked external services:
- Full webhook processing with valid HMAC → mock DocuSign API → mock MCP → verify DynamoDB write + SES send
- Webhook processing with multiple documents (some succeeding, some failing)
- Timeout scenarios triggering retry behavior

### Infrastructure Tests (Smoke)

CloudFormation template validation:
- `aws cloudformation validate-template` passes
- All parameters declared correctly (NoEcho where required)
- No cross-stack references (Fn::ImportValue, DependsOn external)
- All required outputs present
- IAM role has exactly the specified permissions (no wildcards beyond SES)
- Deploy + delete cycle completes without errors

### Test File Structure

```
tests/
├── test_hmac_verify.py         # Property + unit tests for HMAC
├── test_docusign_auth.py       # Property + unit tests for JWT
├── test_docusign_api.py        # Property tests for URL construction
├── test_mcp_client.py          # Property tests for SSE parsing
├── test_dynamo_store.py        # Property tests for item construction
├── test_email_notify.py        # Property tests for notification
├── test_lambda_handler.py      # Property + unit tests for handler logic
├── test_integration.py         # Integration tests (mocked externals)
└── conftest.py                 # Shared fixtures, Hypothesis settings
```
