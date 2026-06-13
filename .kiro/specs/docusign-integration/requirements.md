# Requirements Document

## Introduction

This feature integrates DocuSign Connect webhooks into the Contract Risk Analyzer platform to automatically process signed contracts. When an envelope is completed (all parties have signed), DocuSign sends a webhook notification to an API Gateway endpoint. A Lambda function verifies the webhook authenticity via HMAC-SHA256 signature, downloads the signed PDF documents from the DocuSign API using JWT authentication, runs them through the MCP risk analysis pipeline (parse_document → analyze_contract_risk), stores results in DynamoDB, and sends email notifications with risk summaries via SES. The feature is an **optional, independently deployable** component — packaged as a standalone CloudFormation template (`docusign_integration_stack.yaml`) at the project root that can be deployed or removed without affecting the core platform. All DocuSign credentials are CloudFormation parameters so each client can deploy with their own DocuSign account.

## Glossary

- **DocuSign_Connect**: DocuSign's webhook notification service that sends HTTP POST requests to configured endpoints when envelope events occur
- **Envelope**: A DocuSign container that holds documents to be signed; an envelope is "completed" when all recipients have finished signing
- **Webhook_Lambda**: The Lambda function (`contract-analyzer-docusign-prod`) that receives DocuSign Connect webhooks, verifies HMAC signatures, downloads signed documents, runs MCP analysis, stores results in DynamoDB, and sends email notifications
- **HMAC_Key**: The shared secret key used to compute HMAC-SHA256 signatures for verifying webhook payload authenticity (stored as a NoEcho CloudFormation parameter)
- **Webhook_Endpoint**: The publicly accessible API Gateway endpoint (`/webhook/docusign`) that receives DocuSign Connect POST notifications
- **JWT_Authentication**: DocuSign's server-to-server authentication method using a JSON Web Token signed with an RSA private key to obtain access tokens
- **Integration_Key**: The DocuSign application client ID used in JWT authentication (also called "client_id")
- **RSA_Private_Key**: The PEM-encoded private key used to sign JWT assertions for DocuSign API authentication (stored as a NoEcho CloudFormation parameter)
- **DocuSign_User_ID**: The GUID of the DocuSign user on whose behalf API calls are made
- **DocuSign_Account_ID**: The GUID of the DocuSign API account (used in API endpoint paths)
- **Account_Base_URI**: The base URL for the DocuSign account's REST API (e.g., `https://na4.docusign.net`)
- **DynamoDB_Table**: The existing `contract-risk-analyses` DynamoDB table where analysis results are stored
- **Notification_Recipient**: The email address that receives risk analysis notification emails via SES
- **DocuSign_Integration_Stack**: The standalone, optional CloudFormation template (`docusign_integration_stack.yaml`) that provisions all DocuSign integration resources independently from the core platform
- **Core_Platform**: The existing project infrastructure (MCP server on EKS, API Gateway Lambda, web UI, DynamoDB) that operates independently of the DocuSign integration feature
- **MCP_Endpoint**: The HTTP endpoint of the MCP server used for document parsing and risk analysis
- **Envelope_ID**: The unique identifier assigned by DocuSign to each envelope

## Requirements

### Requirement 1: API Gateway Webhook Endpoint

**User Story:** As a platform operator, I want a publicly accessible webhook endpoint provisioned via CloudFormation, so that DocuSign Connect can deliver envelope completion notifications to the platform.

#### Acceptance Criteria

1. WHEN the CloudFormation stack is deployed, THE DocuSign_Integration_Stack SHALL create an API Gateway REST API with a POST method on the `/webhook/docusign` resource path
2. THE Webhook_Endpoint SHALL be publicly accessible without API key authentication, as webhook authenticity is verified via HMAC signature validation within the Webhook_Lambda
3. WHEN a POST request is received at the Webhook_Endpoint, THE API Gateway SHALL forward the complete request body and all headers (including `X-DocuSign-Signature-1`) to the Webhook_Lambda via Lambda proxy integration
4. THE DocuSign_Integration_Stack SHALL output the full webhook URL (including stage and path) as a stack output named `WebhookUrl` so operators can configure it in DocuSign Connect settings
5. THE API Gateway SHALL be deployed with a stage named `prod`
6. IF a request uses any HTTP method other than POST on the `/webhook/docusign` path, THEN THE API Gateway SHALL return HTTP 405 Method Not Allowed

### Requirement 2: HMAC Signature Verification

**User Story:** As a security engineer, I want incoming webhooks verified via HMAC-SHA256 signature, so that only authentic DocuSign notifications are processed and forged requests are rejected.

#### Acceptance Criteria

1. WHEN the Webhook_Lambda receives a POST request, THE Webhook_Lambda SHALL extract the `X-DocuSign-Signature-1` header value from the request
2. WHEN the signature header is present, THE Webhook_Lambda SHALL compute an HMAC-SHA256 digest of the raw request body using the configured HMAC_Key, base64-encode the digest, and compare it to the header value
3. IF the computed HMAC-SHA256 signature matches the `X-DocuSign-Signature-1` header value, THEN THE Webhook_Lambda SHALL proceed with processing the webhook payload
4. IF the `X-DocuSign-Signature-1` header is missing or the computed signature does not match the header value, THEN THE Webhook_Lambda SHALL return HTTP 401 Unauthorized and SHALL NOT process the payload
5. THE Webhook_Lambda SHALL perform the signature comparison using a constant-time comparison function to prevent timing attacks
6. THE HMAC_Key SHALL be passed to the Webhook_Lambda as an environment variable sourced from a NoEcho CloudFormation parameter named `DocuSignHmacKey`

### Requirement 3: Webhook Payload Processing

**User Story:** As a platform operator, I want the Lambda to extract envelope and document metadata from the webhook payload, so that signed documents can be identified and downloaded.

#### Acceptance Criteria

1. WHEN the HMAC signature is verified, THE Webhook_Lambda SHALL parse the JSON webhook payload and extract the envelope ID from the payload
2. WHEN the webhook event type is `envelope-completed`, THE Webhook_Lambda SHALL return HTTP 200 OK immediately after acknowledging receipt and then proceed with document download and analysis
3. IF the webhook event type is not `envelope-completed`, THEN THE Webhook_Lambda SHALL return HTTP 200 OK and log the event type without performing any further processing
4. WHEN the envelope ID is extracted, THE Webhook_Lambda SHALL extract the list of document IDs and document names from the webhook payload for download
5. THE Webhook_Lambda SHALL log the envelope ID, event type, and number of documents identified in a structured JSON log entry for each processed webhook

### Requirement 4: DocuSign JWT Authentication

**User Story:** As a platform operator, I want the Lambda to authenticate with DocuSign using JWT grant, so that it can download signed documents from the DocuSign API without interactive user consent.

#### Acceptance Criteria

1. WHEN the Webhook_Lambda needs to download documents, THE Webhook_Lambda SHALL construct a JWT assertion containing the Integration_Key as issuer, the DocuSign_User_ID as subject, the DocuSign OAuth token endpoint as audience, and the `signature impersonation` scope
2. THE Webhook_Lambda SHALL sign the JWT assertion using the RSA_Private_Key with the RS256 algorithm
3. WHEN the JWT assertion is constructed, THE Webhook_Lambda SHALL exchange it for an access token by posting to the DocuSign OAuth token endpoint (`https://account-d.docusign.com/oauth/token` for demo or `https://account.docusign.com/oauth/token` for production)
4. IF the OAuth token request fails and no valid access token is present in the response body, THEN THE Webhook_Lambda SHALL log the error response and raise an exception to signal invocation failure
5. THE Webhook_Lambda SHALL cache the access token for the duration of the Lambda invocation to avoid redundant token requests when downloading multiple documents from the same envelope
6. THE RSA_Private_Key SHALL be passed to the Webhook_Lambda as an environment variable sourced from a NoEcho CloudFormation parameter named `DocuSignRsaPrivateKey`
7. THE Integration_Key SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `DocuSignIntegrationKey`

### Requirement 5: Signed Document Download

**User Story:** As a contract analyst, I want signed PDF documents automatically downloaded from DocuSign after signing, so that completed contracts enter the risk analysis pipeline without manual retrieval.

#### Acceptance Criteria

1. WHEN an access token is obtained, THE Webhook_Lambda SHALL call the DocuSign Envelopes API (`GET /restapi/v2.1/accounts/{accountId}/envelopes/{envelopeId}/documents/{documentId}`) to download each document identified in the webhook payload
2. THE Webhook_Lambda SHALL use the Account_Base_URI and DocuSign_Account_ID to construct the full API URL for document download
3. THE Webhook_Lambda SHALL include the access token in the `Authorization: Bearer <token>` header for each DocuSign API request
4. IF a document download request returns an HTTP error status (4xx or 5xx), THEN THE Webhook_Lambda SHALL log the error with the envelope ID and document ID, treat the download as a complete failure for that document, and continue processing remaining documents in the envelope
5. WHEN a document is downloaded successfully, THE Webhook_Lambda SHALL retain the binary PDF content in memory for MCP analysis without writing to persistent storage
6. THE DocuSign_Account_ID SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `DocuSignAccountId`
7. THE Account_Base_URI SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `DocuSignBaseUri`

### Requirement 6: MCP Risk Analysis Pipeline

**User Story:** As a contract analyst, I want each signed document analyzed for risk through the MCP pipeline, so that risky clauses and missing protections are identified automatically upon contract completion.

#### Acceptance Criteria

1. WHEN a signed PDF document is downloaded, THE Webhook_Lambda SHALL invoke the MCP `parse_document` tool with the document content base64-encoded, the filename, and encoding set to `base64`
2. WHEN the MCP `parse_document` tool returns extracted text, THE Webhook_Lambda SHALL invoke the MCP `analyze_contract_risk` tool with the extracted text and contract type `general`
3. THE Webhook_Lambda SHALL call the MCP_Endpoint using JSON-RPC 2.0 format with headers `Content-Type: application/json`, `Accept: application/json, text/event-stream`, and `X-API-Key` set to the configured MCP API key
4. THE Webhook_Lambda SHALL handle SSE-formatted responses from the MCP server by parsing `event:` and `data:` lines to extract the JSON-RPC result
5. IF the MCP `parse_document` tool returns an error or empty extracted text for a document, THEN THE Webhook_Lambda SHALL record the error for that document and raise an exception to signal invocation failure for retry
6. IF the MCP endpoint does not respond within 60 seconds or returns a connection error, THEN THE Webhook_Lambda SHALL log the connection error with the envelope ID and raise an exception to signal invocation failure for retry; WHEN multiple retriable errors occur simultaneously (e.g., both timeout and connection refused), THE Webhook_Lambda SHALL prioritize the timeout error in the log message
7. THE MCP_Endpoint and MCP API key SHALL be passed to the Webhook_Lambda as environment variables sourced from CloudFormation parameters named `McpEndpoint` and `McpApiKey`

### Requirement 7: DynamoDB Result Storage

**User Story:** As a platform operator, I want analysis results stored in DynamoDB with the DocuSign envelope metadata, so that there is a queryable audit trail of all analyzed signed contracts.

#### Acceptance Criteria

1. WHEN a document analysis is completed, THE Webhook_Lambda SHALL write a record to the DynamoDB_Table with the envelope ID and document ID as the composite key
2. THE DynamoDB record SHALL contain: envelope_id (partition key), document_id (sort key), document_name, risk_score, risk_level, total_issues, flagged_clauses, missing_protections, summary, source (set to `docusign`), analyzed_at (ISO 8601 timestamp), and envelope_status
3. IF the DynamoDB write operation fails, THEN THE Webhook_Lambda SHALL log the error with the envelope ID and document ID and continue processing remaining documents without raising an exception
4. THE Webhook_Lambda IAM role SHALL have `dynamodb:PutItem` permission scoped to the DynamoDB_Table ARN
5. THE DynamoDB_Table name SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `DynamoDbTableName` with a default value of `contract-risk-analyses`

### Requirement 8: Email Notification Delivery

**User Story:** As a contract analyst, I want to receive an email notification with the risk summary when a signed contract is analyzed, so that I am immediately informed of high-risk findings without checking a dashboard.

#### Acceptance Criteria

1. WHEN all documents in an envelope have been analyzed (including envelopes with zero documents), THE Webhook_Lambda SHALL compose an email notification containing: envelope ID, number of documents analyzed, and for each document — the risk score, risk level, total issues count, and summary
2. WHEN the notification is composed, THE Webhook_Lambda SHALL send it via SES to the configured Notification_Recipient using the configured sender address
3. THE email subject SHALL follow the format `[Contract Risk] Envelope <envelope_id> - <highest_risk_level> Risk`
4. IF the SES send operation fails, THEN THE Webhook_Lambda SHALL log the error and continue without raising an exception (notification failure is non-fatal)
5. THE Webhook_Lambda IAM role SHALL have `ses:SendEmail` permission scoped to the verified domain identity ARN in the deployment region
6. THE Notification_Recipient SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `NotificationEmail`
7. THE sender address SHALL be passed to the Webhook_Lambda as an environment variable sourced from a CloudFormation parameter named `SenderEmail` with a default value of `contracts@cloudageglobal.com`

### Requirement 9: Error Handling and Retry Configuration

**User Story:** As a platform operator, I want failed webhook processing captured and retried, so that transient failures do not result in lost contract analyses.

#### Acceptance Criteria

1. THE Webhook_Lambda SHALL be configured with a timeout of 120 seconds to allow sufficient time for document download, MCP analysis, DynamoDB writes, and email notification
2. THE Webhook_Lambda SHALL be configured with a dead-letter queue (SQS queue) to capture invocation failures after the Lambda service exhausts its retry attempts
3. IF the DocuSign API or MCP endpoint returns a retriable error (connection timeout, HTTP 5xx, DNS failure), THEN THE Webhook_Lambda SHALL raise an exception to signal invocation failure to the Lambda service for retry, regardless of whether the error occurs during a critical or non-critical operation
4. THE Webhook_Lambda CloudWatch log group SHALL retain logs for 14 days
5. WHEN the Webhook_Lambda processes a webhook, THE Webhook_Lambda SHALL log structured JSON entries containing: envelope_id, event_type, processing_status (success/partial/failure), documents_processed count, and error details when applicable
6. THE Webhook_Lambda SHALL be configured with 512 MB memory to accommodate PDF document processing in memory

### Requirement 10: IAM Permissions and Security

**User Story:** As a security engineer, I want the DocuSign integration to follow least-privilege IAM, so that compromised components have minimal blast radius.

#### Acceptance Criteria

1. THE Webhook_Lambda IAM role SHALL have `dynamodb:PutItem` permission scoped to the DynamoDB_Table ARN only
2. THE Webhook_Lambda IAM role SHALL have `ses:SendEmail` permission scoped to the verified domain identity ARN in the deployment region
3. THE Webhook_Lambda IAM role SHALL have CloudWatch Logs permissions (`logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`) scoped to the function's log group ARN
4. THE Webhook_Lambda IAM role SHALL have `sqs:SendMessage` permission scoped to the dead-letter queue ARN only
5. THE Webhook_Lambda IAM role SHALL NOT have any permissions beyond those specified in criteria 1 through 4
6. THE DocuSignHmacKey and DocuSignRsaPrivateKey CloudFormation parameters SHALL be declared with `NoEcho: true` to prevent their values from appearing in stack events, change sets, or the AWS Console
7. THE API Gateway resource policy SHALL allow invocations from any source IP (required for DocuSign Connect which sends from rotating IP ranges)

### Requirement 11: Standalone CloudFormation Template and Parameterization

**User Story:** As a platform operator, I want the DocuSign integration infrastructure defined in a standalone CloudFormation template with parameterized credentials, so that each client can deploy the integration with their own DocuSign account without modifying template code.

#### Acceptance Criteria

1. THE DocuSign_Integration_Stack SHALL be defined in a standalone template file named `docusign_integration_stack.yaml` at the project root, separate from all other existing CloudFormation templates
2. THE DocuSign_Integration_Stack SHALL accept the following parameters: `DocuSignIntegrationKey` (String), `DocuSignUserId` (String), `DocuSignAccountId` (String), `DocuSignBaseUri` (String, default: `https://na4.docusign.net`), `DocuSignHmacKey` (String, NoEcho), `DocuSignRsaPrivateKey` (String, NoEcho), `McpEndpoint` (String, default: MCP LB endpoint), `McpApiKey` (String, NoEcho), `DynamoDbTableName` (String, default: `contract-risk-analyses`), `NotificationEmail` (String), `SenderEmail` (String, default: `contracts@cloudageglobal.com`)
3. THE DocuSign_Integration_Stack SHALL provision all resources self-contained within the template, including API Gateway, Webhook_Lambda, IAM role, SQS dead-letter queue, and CloudWatch log group, without referencing or importing outputs from any other CloudFormation stack
4. THE DocuSign_Integration_Stack SHALL output the webhook URL, Lambda function ARN, and dead-letter queue URL as stack outputs
5. WHEN the stack is updated with new DocuSign credential parameter values, THE DocuSign_Integration_Stack SHALL update the Webhook_Lambda environment variables to use the new values without requiring redeployment of any other stack

### Requirement 12: Feature Isolation and Optional Deployment

**User Story:** As a platform operator, I want the DocuSign integration to be fully isolated from other project components, so that the core platform operates flawlessly whether or not the DocuSign stack is deployed.

#### Acceptance Criteria

1. THE Core_Platform (MCP server, API Gateway Lambda, web UI, EKS cluster, DynamoDB table) SHALL deploy, operate, and serve requests successfully without the DocuSign_Integration_Stack being deployed
2. THE DocuSign_Integration_Stack SHALL NOT create, modify, or depend on any resources defined in the `api_and_email_stack.yaml`, `gateway_config.yaml`, `eks_cluster.yaml`, `email_ingestion_stack.yaml`, or `dynamodb_table.yaml` templates
3. THE Webhook_Lambda SHALL connect to the MCP server using the `McpEndpoint` parameter value passed at stack deployment time, and SHALL NOT require the MCP server to have any configuration or awareness of the DocuSign integration
4. THE DocuSign_Integration_Stack SHALL create its own dedicated IAM role, SQS dead-letter queue, and CloudWatch log group without sharing these resources with any other stack
5. IF the DocuSign_Integration_Stack is deleted, THEN THE Core_Platform SHALL continue operating without errors, degradation, or configuration changes
6. IF the DocuSign_Integration_Stack is deployed after the Core_Platform, THEN THE DocuSign_Integration_Stack SHALL not require any updates or redeployments to the Core_Platform stacks
7. THE Webhook_Lambda source code and dependencies SHALL reside in a `docusign_integration/` directory and SHALL NOT import modules from or share runtime dependencies with the `api_gateway/`, `email_ingestion/`, `mcp_server_project/`, or `web_ui/` directories
8. THE `deploy_all.sh` script SHALL treat the DocuSign_Integration_Stack as optional by deploying it only when an `ENABLE_DOCUSIGN` environment variable is set to `true`, and SHALL skip deployment without error when the variable is absent or set to any other value; IF deployment fails when `ENABLE_DOCUSIGN` is `true`, THEN THE deploy script SHALL exit with an error
9. THE `teardown.sh` script SHALL treat the DocuSign_Integration_Stack as optional by deleting it only when the stack exists in the account, and SHALL skip deletion without error when the stack is not present
