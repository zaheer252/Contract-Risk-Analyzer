# Requirements Document

## Introduction

The REST API Channel provides a programmatic HTTP endpoint for submitting contracts to the Contract Risk Analyzer platform. It enables third-party integrations, CI/CD pipelines, and automated systems to submit documents for risk analysis via a standard REST interface. The channel is deployed as a standalone, optional CloudFormation stack (similar to the email ingestion stack) using API Gateway + Lambda, and communicates with the existing MCP server on EKS for document parsing and analysis.

## Glossary

- **REST_API_Stack**: The standalone CloudFormation stack (`rest_api_stack.yaml`) that provisions the API Gateway, Lambda function, IAM roles, and supporting resources for the REST API channel
- **API_Gateway**: The Amazon API Gateway REST API that exposes the HTTP endpoint for contract submission
- **API_Lambda**: The AWS Lambda function (`api_gateway/lambda_handler.py`) that processes incoming requests, calls the MCP server, and returns analysis results
- **MCP_Server**: The FastMCP service running on EKS that provides document parsing, risk analysis, and summarization tools
- **API_Key**: The API Gateway API key used for authenticating client requests via the `x-api-key` header
- **Usage_Plan**: The API Gateway usage plan that associates API keys with rate limiting and throttling policies
- **DynamoDB_Table**: The existing `contract-risk-analyses` DynamoDB table used for storing analysis results
- **Deploy_Script**: The `deploy_all.sh` script that orchestrates full platform deployment with optional feature toggles
- **Caller**: Any external system, developer, or automated process that submits documents to the REST API endpoint

## Requirements

### Requirement 1: API Gateway REST Endpoint

**User Story:** As a developer integrating with the Contract Risk Analyzer, I want a REST API endpoint that accepts document submissions, so that I can programmatically submit contracts for risk analysis without using the web UI.

#### Acceptance Criteria

1. THE REST_API_Stack SHALL provision an API Gateway REST API with a `/analyze` resource that accepts POST requests
2. THE REST_API_Stack SHALL provision an API Gateway `/health` resource that accepts GET requests
3. WHEN a POST request is received at `/analyze`, THE API_Gateway SHALL forward the request to the API_Lambda using proxy integration
4. WHEN an OPTIONS request is received, THE API_Gateway SHALL return CORS preflight headers without invoking the API_Lambda
5. THE API_Gateway SHALL deploy a `prod` stage with stage-level logging enabled

### Requirement 2: Request Payload Handling

**User Story:** As a developer, I want to submit documents as base64-encoded content in a JSON payload, so that I can send binary files (PDF, DOCX) through the REST API.

#### Acceptance Criteria

1. WHEN a POST request is received at `/analyze`, THE API_Lambda SHALL accept a JSON body containing `filename` (string), `content` (base64-encoded string), and optionally `contract_type` (string)
2. WHEN the `filename` field is missing from the request body, THE API_Lambda SHALL return HTTP 400 with an error message specifying the required fields
3. WHEN the `content` field is missing from the request body, THE API_Lambda SHALL return HTTP 400 with an error message specifying the required fields
4. WHEN the request body is not valid JSON, THE API_Lambda SHALL return HTTP 400 with a descriptive parsing error
5. THE API_Lambda SHALL support `contract_type` values of `general`, `vendor`, `saas`, `nda`, `employment`, and `lease`, defaulting to `general` when not provided
6. WHEN the file extension is `.txt`, `.text`, or `.md`, THE API_Lambda SHALL treat the content encoding as plain text
7. WHEN the file extension is `.pdf` or `.docx`, THE API_Lambda SHALL treat the content encoding as base64

### Requirement 3: Document Processing and MCP Integration

**User Story:** As a developer, I want the API to parse my document and return risk analysis results, so that I receive a complete analysis without managing the processing pipeline myself.

#### Acceptance Criteria

1. WHEN a valid document is submitted, THE API_Lambda SHALL call the MCP_Server `parse_document` tool with the document content, filename, and encoding
2. WHEN the MCP_Server returns parsed text, THE API_Lambda SHALL call the `analyze_contract_risk` tool with the extracted text and contract type
3. WHEN the MCP_Server returns parsed text, THE API_Lambda SHALL call the `summarize_text` tool with the extracted text
4. IF the MCP_Server is unreachable (connection refused, DNS resolution failure, or timeout), THEN THE API_Lambda SHALL return HTTP 502 immediately with an error message indicating the analysis service is unavailable, regardless of request content validity
5. IF document parsing returns no extracted text, THEN THE API_Lambda SHALL return HTTP 422 with an error message indicating no text could be extracted
6. IF document parsing fails with an error status, THEN THE API_Lambda SHALL return HTTP 422 with the parsing error details
7. IF an individual MCP tool call (parse_document, analyze_contract_risk, or summarize_text) fails with an HTTP error while the MCP_Server itself is reachable, THEN THE API_Lambda SHALL return HTTP 422 with the tool failure details

### Requirement 4: Response Format

**User Story:** As a developer, I want the analysis results returned as structured JSON, so that I can programmatically parse and act on the risk findings.

#### Acceptance Criteria

1. WHEN analysis completes successfully, THE API_Lambda SHALL return HTTP 200 with a JSON body containing `filename`, `contract_type`, `document` (format and char_count), `risk_analysis`, and `summary` fields
2. THE API_Lambda SHALL include `Content-Type: application/json` header in all responses
3. THE API_Lambda SHALL include `Access-Control-Allow-Origin: *` header in all responses
4. WHEN a GET request is received at `/health`, THE API_Lambda SHALL return HTTP 200 with a JSON body containing `status` set to `healthy` and `service` set to `contract-analyzer`

### Requirement 5: API Key Authentication

**User Story:** As a platform operator, I want the REST API protected by API key authentication, so that only authorized callers can submit documents for analysis.

#### Acceptance Criteria

1. THE REST_API_Stack SHALL create an API Gateway API key for authenticating requests
2. THE REST_API_Stack SHALL create a Usage_Plan that associates the API key with the REST API `prod` stage
3. WHEN a POST request to `/analyze` does not include a valid `x-api-key` header, THE API_Gateway SHALL return HTTP 403 with a forbidden message, and IF the API_Gateway authentication mechanism is misconfigured, THE API_Gateway SHALL block all requests rather than allowing unauthenticated access
4. THE REST_API_Stack SHALL output the API key value in the CloudFormation stack outputs for retrieval by the deployer
5. THE API_Gateway SHALL require the `x-api-key` header on the POST `/analyze` method
6. THE API_Gateway SHALL NOT require the `x-api-key` header on the GET `/health` method or OPTIONS requests

### Requirement 6: Rate Limiting and Throttling

**User Story:** As a platform operator, I want rate limiting on the REST API, so that the MCP server is protected from excessive request volume.

#### Acceptance Criteria

1. THE Usage_Plan SHALL enforce a rate limit of 10 requests per second (steady-state)
2. THE Usage_Plan SHALL enforce a burst limit of 20 requests
3. THE Usage_Plan SHALL enforce a daily quota of 1000 requests per API key
4. WHEN a caller exceeds the rate limit, THE API_Gateway SHALL return HTTP 429 with a throttling error message

### Requirement 7: CORS Configuration

**User Story:** As a frontend developer, I want the REST API to support CORS, so that browser-based applications can call the API directly.

#### Acceptance Criteria

1. WHEN an OPTIONS request is received, THE API_Gateway SHALL return `Access-Control-Allow-Origin: *` header
2. WHEN an OPTIONS request is received, THE API_Gateway SHALL return `Access-Control-Allow-Methods: POST, GET, OPTIONS` header
3. WHEN an OPTIONS request is received, THE API_Gateway SHALL return `Access-Control-Allow-Headers: Content-Type, x-api-key` header
4. THE API_Lambda SHALL include `Access-Control-Allow-Origin: *` header in all responses

### Requirement 8: Standalone CloudFormation Stack

**User Story:** As a platform operator, I want the REST API deployed as an independent CloudFormation stack, so that I can deploy, update, or remove it without affecting the core platform or other channels.

#### Acceptance Criteria

1. THE REST_API_Stack SHALL be defined in a standalone CloudFormation template file named `rest_api_stack.yaml`
2. THE REST_API_Stack SHALL have zero hard dependencies on other CloudFormation stacks in the project
3. THE REST_API_Stack SHALL accept `McpEndpoint` as a parameter with a default value pointing to the MCP_Server load balancer URL
4. THE REST_API_Stack SHALL accept `McpApiKey` as a NoEcho parameter for MCP server authentication
5. THE REST_API_Stack SHALL provision its own IAM role with least-privilege permissions for the API_Lambda
6. THE REST_API_Stack SHALL provision its own CloudWatch log group for the API_Lambda
7. THE REST_API_Stack SHALL output the API endpoint URL, API key ID, and Lambda function ARN

### Requirement 9: DynamoDB Integration (Optional)

**User Story:** As a platform operator, I want analysis results stored in DynamoDB when the table exists, so that the audit trail remains complete across all submission channels.

#### Acceptance Criteria

1. THE REST_API_Stack SHALL accept an `EnableDynamoDB` parameter with allowed values `true` and `false`, defaulting to `true`
2. WHERE `EnableDynamoDB` is set to `true`, THE REST_API_Stack SHALL grant the API_Lambda IAM permissions to write to the `contract-risk-analyses` DynamoDB table
3. WHERE `EnableDynamoDB` is set to `true`, THE API_Lambda SHALL store analysis results in the DynamoDB_Table after processing, including both successful results and failed processing attempts with error details
4. WHERE `EnableDynamoDB` is set to `false`, THE API_Lambda SHALL skip DynamoDB storage and return results without persistence
5. IF DynamoDB write fails, THEN THE API_Lambda SHALL log the error and still return the analysis results to the Caller (non-blocking)

### Requirement 10: Deploy Script Integration

**User Story:** As a platform operator, I want the REST API stack deployable via the existing `deploy_all.sh` script with a feature toggle, so that deployment follows the same pattern as other optional features.

#### Acceptance Criteria

1. THE Deploy_Script SHALL support an `ENABLE_REST_API` environment variable that defaults to unset (disabled)
2. WHEN `ENABLE_REST_API` is set to `true`, THE Deploy_Script SHALL deploy the REST_API_Stack using CloudFormation
3. WHEN `ENABLE_REST_API` is not set to `true`, THE Deploy_Script SHALL skip REST API deployment and print an informational message
4. THE Deploy_Script SHALL package the `api_gateway/` directory as a Lambda zip and deploy the code after stack creation
5. THE Deploy_Script SHALL pass the current MCP endpoint URL and MCP API key as stack parameters

### Requirement 11: Lambda Function Configuration

**User Story:** As a platform operator, I want the Lambda function configured with appropriate resource limits and environment variables, so that it can reliably process document analysis requests.

#### Acceptance Criteria

1. THE REST_API_Stack SHALL configure the API_Lambda with a timeout of 60 seconds
2. THE REST_API_Stack SHALL configure the API_Lambda with 512 MB of memory
3. THE REST_API_Stack SHALL configure the API_Lambda with Python 3.11 runtime
4. THE REST_API_Stack SHALL set the `MCP_ENDPOINT` environment variable on the API_Lambda to the value of the `McpEndpoint` parameter
5. THE REST_API_Stack SHALL set the `MCP_API_KEY` environment variable on the API_Lambda to the value of the `McpApiKey` parameter
6. THE REST_API_Stack SHALL provision a dead-letter queue (SQS) for capturing Lambda invocation failures
