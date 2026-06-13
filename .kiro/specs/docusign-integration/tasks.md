# Implementation Plan: DocuSign Integration

## Overview

This plan implements the standalone, optional DocuSign Connect webhook integration for the Contract Risk Analyzer platform. The implementation creates a new `docusign_integration/` directory with all Lambda modules (HMAC verification, JWT auth, document download, MCP analysis, DynamoDB storage, SES notification), a CloudFormation template (`docusign_integration_stack.yaml`) at the project root, a `package.sh` build script, and updates to `deploy_all.sh` and `teardown.sh` for opt-in deployment. All code is new — nothing exists yet in `docusign_integration/`.

## Tasks

- [x] 1. Create Lambda module structure and core utilities
  - [x] 1.1 Create `docusign_integration/hmac_verify.py` with HMAC-SHA256 signature verification
    - Implement `verify_hmac_signature(body: bytes, signature_header: str, hmac_key: str) -> bool`
    - Use `hmac.new()` with `hashlib.sha256` to compute digest of raw body
    - Base64-encode the computed digest and compare with `hmac.compare_digest()` (constant-time)
    - Return `False` if signature_header is empty or None
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5_

  - [x] 1.2 Create `docusign_integration/docusign_auth.py` with JWT construction and token exchange
    - Implement `build_jwt_assertion(integration_key: str, user_id: str, oauth_endpoint: str, private_key_pem: str) -> str`
    - Set JWT claims: `iss` = integration_key, `sub` = user_id, `aud` = oauth endpoint hostname, `iat` = now, `exp` = now + 3600, `scope` = `signature impersonation`
    - Sign with RS256 algorithm using PyJWT (`jwt.encode()` with `algorithm="RS256"`)
    - Implement `get_access_token(assertion: str, oauth_endpoint: str) -> str`
    - POST to `{oauth_endpoint}/oauth/token` with `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer&assertion={jwt}`
    - Cache token in module-level variable for Lambda invocation lifetime
    - Raise exception on HTTP error (retriable for timeout/5xx, fatal for 4xx config errors)
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7_

  - [x] 1.3 Create `docusign_integration/docusign_api.py` with document download client
    - Implement `build_document_url(base_uri: str, account_id: str, envelope_id: str, document_id: str) -> str`
    - Strip trailing slash from base_uri, construct `/restapi/v2.1/accounts/{account_id}/envelopes/{envelope_id}/documents/{document_id}`
    - Implement `download_document(url: str, access_token: str) -> bytes`
    - Use `Authorization: Bearer {token}` header
    - On HTTP 4xx: log error, return None (non-fatal, per-document failure)
    - On HTTP 5xx or timeout: raise exception (retriable)
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7_

  - [x] 1.4 Create `docusign_integration/mcp_client.py` with MCP tool invocation and SSE parsing
    - Implement `call_mcp_tool(endpoint: str, api_key: str, tool_name: str, arguments: dict) -> dict`
    - Send JSON-RPC 2.0 request with headers: `Content-Type: application/json`, `Accept: application/json, text/event-stream`, `X-API-Key: {key}`
    - Implement `parse_sse_response(response_text: str) -> dict` to extract JSON-RPC result from SSE `data:` lines
    - Handle both plain JSON and SSE-wrapped responses
    - 60-second timeout; raise `McpConnectionError` on timeout/connection failure (retriable)
    - On non-connection MCP errors: return error dict (non-fatal per-document)
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_

- [x] 2. Create data layer and notification modules
  - [x] 2.1 Create `docusign_integration/dynamo_store.py` with DynamoDB write operations
    - Implement `store_analysis_result(table_name: str, envelope_id: str, document_id: str, document_name: str, risk_result: dict, sender_name: str, sender_email: str) -> bool`
    - Construct DynamoDB item with: envelope_id (PK), document_id (SK), document_name, risk_score, risk_level, total_issues, flagged_clauses, missing_protections, summary, source="docusign", analyzed_at (ISO 8601), envelope_status="completed", sender_name, sender_email
    - Use `boto3.resource('dynamodb')` for PutItem
    - On failure: log error with envelope_id and document_id, return False (non-fatal)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5_

  - [x] 2.2 Create `docusign_integration/email_notify.py` with SES notification formatting and sending
    - Implement `compose_notification(envelope_id: str, results: list) -> tuple[str, str]` returning (subject, body)
    - Subject format: `[Contract Risk] Envelope {envelope_id} - {highest_risk_level} Risk`
    - Body includes: envelope ID, document count, per-document risk score/level/issues/flagged clauses/missing protections/summary
    - Implement `send_notification(sender: str, recipient: str, subject: str, body: str) -> bool`
    - Use `boto3.client('ses').send_email()` 
    - On failure: log error, return False (non-fatal)
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7_

  - [x] 2.3 Create `docusign_integration/requirements.txt` with pinned dependencies
    - Add `PyJWT==2.8.0`
    - Add `cryptography>=41.0.0`
    - These are bundled in the Lambda zip via `package.sh`, not available in Lambda runtime
    - _Requirements: 4.2, 12.7_

- [x] 3. Create main Lambda handler and orchestration
  - [x] 3.1 Create `docusign_integration/lambda_handler.py` with full webhook processing pipeline
    - Implement `lambda_handler(event, context)` as the Lambda entry point
    - Extract raw body and `X-DocuSign-Signature-1` header from Lambda proxy event
    - Step 1: Verify HMAC signature → return 401 if invalid
    - Step 2: Parse JSON payload, extract event type → return 200 (ignored) if not `envelope-completed`
    - Step 3: Extract envelope_id, document list (id + name), sender info from payload
    - Step 4: Obtain DocuSign access token via JWT auth
    - Step 5: Loop through documents: download → MCP parse_document → MCP analyze_contract_risk → DynamoDB store
    - Step 6: Send SES email notification with aggregated results
    - Return 200 with status (processed/partial) and document counts
    - Implement structured JSON logging (envelope_id, event_type, processing_status, documents_processed, error details)
    - Classify errors: connection timeouts/5xx → raise (retriable); 4xx/parse/DynamoDB/SES → log and continue
    - _Requirements: 2.1–2.6, 3.1–3.5, 5.4, 6.5, 6.6, 7.3, 8.4, 9.3, 9.5_

- [~] 4. Checkpoint - Verify Lambda modules
  - Ensure all modules import correctly and have no syntax errors.
  - Run `python -c "import docusign_integration.lambda_handler"` to verify imports (from project root with PYTHONPATH).
  - Ask the user if questions arise.

- [x] 5. Create CloudFormation template
  - [x] 5.1 Create `docusign_integration_stack.yaml` at project root with Parameters and API Gateway resources
    - Define all 12 parameters: DocuSignIntegrationKey, DocuSignUserId, DocuSignAccountId, DocuSignBaseUri (default: `https://na4.docusign.net`), DocuSignHmacKey (NoEcho), DocuSignRsaPrivateKey (NoEcho), DocuSignOAuthEndpoint (default: `https://account.docusign.com`), McpEndpoint (default: MCP LB endpoint), McpApiKey (NoEcho), DynamoDbTableName (default: `contract-risk-analyses`), NotificationEmail, SenderEmail (default: `contracts@cloudageglobal.com`)
    - Create `AWS::ApiGateway::RestApi` (regional, name: `contract-analyzer-docusign`)
    - Create `/webhook/docusign` resource path with `AWS::ApiGateway::Resource`
    - Create POST method with Lambda proxy integration (`AWS_PROXY`)
    - Create ANY method with mock integration returning 405 Method Not Allowed
    - Create `AWS::ApiGateway::Deployment` and `AWS::ApiGateway::Stage` (stage: `prod`)
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 11.1, 11.2, 11.3_

  - [x] 5.2 Add Lambda function, IAM role, DLQ, and log group to the template
    - Create `AWS::SQS::Queue` (DLQ: `contract-analyzer-docusign-dlq`, 14-day retention)
    - Create `AWS::Logs::LogGroup` (`/aws/lambda/contract-analyzer-docusign-prod`, 14-day retention)
    - Create `AWS::IAM::Role` with least-privilege: dynamodb:PutItem (scoped to table ARN), ses:SendEmail (scoped to domain identity ARN), logs:CreateLogGroup/CreateLogStream/PutLogEvents (scoped to log group ARN), sqs:SendMessage (scoped to DLQ ARN)
    - Create `AWS::Lambda::Function` (runtime: python3.11, handler: lambda_handler.lambda_handler, timeout: 120s, memory: 512MB, DeadLetterConfig → DLQ, ZipFile placeholder code)
    - Set all 12 environment variables from parameters
    - Create `AWS::Lambda::Permission` allowing apigateway.amazonaws.com to invoke
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 12.4_

  - [x] 5.3 Add Stack Outputs to the template
    - Output `WebhookUrl`: full URL `https://{RestApi}.execute-api.{Region}.amazonaws.com/prod/webhook/docusign`
    - Output `LambdaFunctionArn`: Lambda function ARN
    - Output `DeadLetterQueueUrl`: SQS DLQ URL
    - Verify no `Fn::ImportValue` or cross-stack references exist in the template
    - _Requirements: 11.4, 11.5, 12.1, 12.2, 12.3, 12.5, 12.6_

- [x] 6. Create package.sh build script
  - [x] 6.1 Create `docusign_integration/package.sh` to build Lambda deployment zip
    - Create bash script that: creates temp directory, copies all `.py` files from `docusign_integration/`
    - Install dependencies from `requirements.txt` into temp dir (`pip install -r requirements.txt -t .`)
    - Create zip file at `/tmp/docusign_lambda.zip` containing all Python files and dependency packages
    - Make script executable (`chmod +x`)
    - Script should be runnable from project root: `./docusign_integration/package.sh`
    - _Requirements: 4.2, 12.7_

- [x] 7. Integrate with deployment and teardown scripts
  - [x] 7.1 Update `deploy_all.sh` with optional DocuSign deployment step
    - Add a new step (after email ingestion or at the end) gated by `ENABLE_DOCUSIGN=true` environment variable
    - When enabled: run `./docusign_integration/package.sh` to build zip, deploy/update CloudFormation stack with all parameters, wait for completion, run `aws lambda update-function-code` with the zip
    - When not enabled: print informational skip message (`ⓘ DocuSign integration skipped (set ENABLE_DOCUSIGN=true to enable)`)
    - Follow same pattern as ENABLE_EMAIL_INGESTION step
    - _Requirements: 12.8_

  - [x] 7.2 Update `teardown.sh` with optional DocuSign stack deletion
    - Add step to check if `contract-analyzer-docusign` stack exists in the account
    - If exists: delete the stack and wait for completion
    - If not exists: print informational skip message
    - Follow same pattern as email ingestion teardown step (no flag required, always clean up if present)
    - _Requirements: 12.9_

- [x] 8. Checkpoint - Validate template and full integration
  - Ensure all tests pass, ask the user if questions arise.
  - Run `aws cloudformation validate-template --template-body file://docusign_integration_stack.yaml` to verify template syntax
  - Verify no cross-stack references exist (grep for `Fn::ImportValue` in the template)
  - Verify `deploy_all.sh` runs without error when `ENABLE_DOCUSIGN` is unset (skip path works)
  - Confirm `teardown.sh` handles missing DocuSign stack gracefully

- [ ]* 9. Write property tests for HMAC verification
  - [ ]* 9.1 Write property test for HMAC signature verification correctness
    - **Property 1: HMAC signature verification correctness**
    - Generate random byte payloads and random HMAC keys
    - Verify: computing HMAC-SHA256 + base64 produces a signature that `verify_hmac_signature` accepts
    - Verify: using a different key or different payload produces a signature that is rejected
    - **Validates: Requirements 2.2, 2.3, 2.4**

- [ ]* 10. Write property tests for JWT, URL construction, SSE parsing, DynamoDB, and email
  - [ ]* 10.1 Write property test for JWT assertion claims
    - **Property 4: JWT assertion contains correct claims**
    - Generate random integration keys, user IDs, and OAuth endpoints
    - Verify: constructed JWT contains correct iss, sub, aud, scope, iat, exp claims
    - **Validates: Requirements 4.1**

  - [ ]* 10.2 Write property test for DocuSign API URL construction
    - **Property 6: DocuSign API URL construction**
    - Generate base URIs with/without trailing slash, random IDs
    - Verify: URL matches pattern with no double slashes between segments
    - **Validates: Requirements 5.2**

  - [ ]* 10.3 Write property test for SSE response parsing
    - **Property 7: SSE response parsing**
    - Generate valid JSON-RPC results, wrap in SSE format
    - Verify: parser extracts original result unchanged; plain JSON also works
    - **Validates: Requirements 6.4**

  - [ ]* 10.4 Write property test for DynamoDB item construction
    - **Property 8: DynamoDB item construction**
    - Generate analysis results with all fields
    - Verify: constructed item has correct PK/SK, all fields present, source="docusign", valid ISO 8601 timestamp
    - **Validates: Requirements 7.1, 7.2**

  - [ ]* 10.5 Write property test for email notification composition
    - **Property 9: Email notification composition**
    - Generate 1+ document results with varying risk levels
    - Verify: subject contains highest risk level, body contains all documents
    - **Validates: Requirements 8.1, 8.3**

- [x] 11. Final checkpoint - Full validation
  - Ensure all tests pass, ask the user if questions arise.
  - Verify all 12 requirements are covered by implementation tasks
  - Run template validation one final time
  - Confirm `package.sh` produces a valid zip with PyJWT and cryptography included

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- No test framework is configured — property tests require `hypothesis` and `pytest` to be installed separately
- The CloudFormation template uses `ZipFile` inline placeholder; the deploy script updates Lambda code after stack creation via `aws lambda update-function-code`
- The Lambda zip (~15MB with cryptography) must be built via `package.sh` before deployment
- Follow the same patterns as `email_ingestion_stack.yaml` for CloudFormation structure
- All modules are self-contained in `docusign_integration/` with no imports from other project directories

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "1.3", "1.4"] },
    { "id": 1, "tasks": ["2.1", "2.2", "2.3"] },
    { "id": 2, "tasks": ["3.1"] },
    { "id": 3, "tasks": ["5.1"] },
    { "id": 4, "tasks": ["5.2", "6.1"] },
    { "id": 5, "tasks": ["5.3"] },
    { "id": 6, "tasks": ["7.1", "7.2"] },
    { "id": 7, "tasks": ["9.1", "10.1", "10.2", "10.3", "10.4", "10.5"] }
  ]
}
```
