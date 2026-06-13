# Implementation Plan: REST API Channel

## Overview

Implement the REST API Channel as a standalone CloudFormation stack (`rest_api_stack.yaml`) following the same pattern as `email_ingestion_stack.yaml`. The primary work is: (1) create the CloudFormation template with API Gateway, Lambda, IAM, DLQ, API key, and usage plan; (2) update the existing Lambda handler for SSE parsing, MCP API key forwarding, and optional DynamoDB persistence; (3) integrate into deploy/teardown scripts with a feature toggle.

## Tasks

- [x] 1. Create CloudFormation template (`rest_api_stack.yaml`)
  - [x] 1.1 Create the template with Parameters, Conditions, and base resources (DLQ, LogGroup, IAM Role)
    - Create `rest_api_stack.yaml` at project root
    - Define Parameters: `McpEndpoint`, `McpApiKey` (NoEcho), `EnableDynamoDB` (true/false), `DynamoDBTableName`
    - Define Condition: `ShouldEnableDynamoDB` (`EnableDynamoDB == 'true'`)
    - Add `DeadLetterQueue` (SQS, 14-day retention, KMS encrypted)
    - Add `ApiLambdaLogGroup` (14-day retention)
    - Add `ApiLambdaRole` with least-privilege policies: CloudWatch Logs, SQS SendMessage, conditional DynamoDB PutItem
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 9.1, 9.2, 11.6_

  - [x] 1.2 Add Lambda function resource with placeholder handler
    - Add `ApiLambdaFunction` resource with Python 3.11 runtime, 60s timeout, 512MB memory
    - Set environment variables: `MCP_ENDPOINT`, `MCP_API_KEY`, `ENABLE_DYNAMODB`, `DYNAMODB_TABLE_NAME`
    - Configure `DeadLetterConfig` pointing to the DLQ
    - Use `ZipFile` inline placeholder handler (same pattern as email stack)
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6_

  - [x] 1.3 Add API Gateway REST API, resources, and methods
    - Add `RestApi` resource
    - Add `/analyze` resource with POST method (Lambda proxy, `apiKeyRequired: true`) and OPTIONS method (MOCK integration for CORS)
    - Add `/health` resource with GET method (Lambda proxy, `apiKeyRequired: false`) and OPTIONS method (MOCK integration for CORS)
    - Configure CORS response parameters on OPTIONS methods (`Content-Type,x-api-key` in Allow-Headers)
    - Add `ApiLambdaPermission` (allow API Gateway to invoke Lambda)
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 5.5, 5.6, 7.1, 7.2, 7.3_

  - [x] 1.4 Add Deployment, Stage, API Key, and Usage Plan
    - Add `ApiDeployment` resource (DependsOn all methods)
    - Add `ProdStage` with stage-level logging enabled
    - Add `ApiKey` resource
    - Add `UsagePlan` with throttle (rate: 10, burst: 20) and quota (1000/day)
    - Add `UsagePlanKey` associating the API key with the usage plan
    - _Requirements: 1.5, 5.1, 5.2, 5.4, 6.1, 6.2, 6.3_

  - [x] 1.5 Add Outputs section
    - Output `ApiEndpointUrl` (the prod stage URL)
    - Output `ApiKeyId` and `ApiKeyValue`
    - Output `LambdaFunctionArn`
    - Output `DeadLetterQueueUrl`
    - _Requirements: 8.7, 5.4_

- [x] 2. Update Lambda handler (`api_gateway/lambda_handler.py`)
  - [x] 2.1 Add MCP API key forwarding and Accept header
    - Read `MCP_API_KEY` from environment
    - Add `Accept: application/json, text/event-stream` header to MCP requests
    - Add `X-API-Key` header to MCP requests when `MCP_API_KEY` is set
    - _Requirements: 3.1, 8.4_

  - [x] 2.2 Add SSE response parsing
    - Implement `_parse_sse_response(raw_body)` function that extracts JSON from `data:` lines
    - Update `_call_mcp_tool` to use `_parse_sse_response` for response body parsing
    - Fall back to plain JSON parsing when response is not SSE format
    - _Requirements: 3.1, 3.2, 3.3_

  - [x] 2.3 Add HTTP 502 error handling for unreachable MCP server
    - Distinguish connection failures (URLError with connection refused, DNS, timeout) from HTTP errors
    - Return HTTP 502 with `"Analysis service unavailable"` message for connection failures
    - Return HTTP 422 for tool-level HTTP errors when server is reachable
    - _Requirements: 3.4, 3.7_

  - [x] 2.4 Add optional DynamoDB persistence
    - Read `ENABLE_DYNAMODB` and `DYNAMODB_TABLE_NAME` from environment
    - Implement `_store_result(filename, contract_type, result, request_id)` using boto3
    - Store item with `analysis_id`, `timestamp`, `channel: rest-api`, `filename`, `contract_type`, `result`
    - Call `_store_result` after successful analysis (non-blocking: catch and log exceptions)
    - _Requirements: 9.3, 9.4, 9.5_

  - [x] 2.5 Update CORS headers to include `x-api-key` in Allow-Headers
    - Change OPTIONS response `Access-Control-Allow-Headers` from `Content-Type, Authorization` to `Content-Type, x-api-key`
    - _Requirements: 7.3_

  - [ ]* 2.6 Write property tests for Lambda handler (Properties 1, 2, 4, 5)
    - **Property 1: File extension determines encoding**
    - **Validates: Requirements 2.6, 2.7**
    - **Property 2: Invalid JSON always produces HTTP 400**
    - **Validates: Requirements 2.4**
    - **Property 4: Successful analysis produces correctly structured response**
    - **Validates: Requirements 4.1, 2.1**
    - **Property 5: All responses include standard headers**
    - **Validates: Requirements 4.2, 4.3, 7.4**

  - [ ]* 2.7 Write property tests for MCP pipeline and DynamoDB (Properties 3, 6)
    - **Property 3: Valid document triggers complete MCP pipeline**
    - **Validates: Requirements 3.1, 3.2, 3.3**
    - **Property 6: DynamoDB failure is non-blocking**
    - **Validates: Requirements 9.5**

- [x] 3. Checkpoint - Validate CloudFormation template
  - Ensure all tests pass, ask the user if questions arise.
  - Run `aws cloudformation validate-template --template-body file://rest_api_stack.yaml` to confirm template syntax
  - Verify no `Fn::ImportValue` references exist (standalone requirement)

- [x] 4. Update deployment and teardown scripts
  - [x] 4.1 Add REST API deployment step to `deploy_all.sh`
    - Add Step 10 (Optional) gated by `ENABLE_REST_API=true` environment variable
    - Package `api_gateway/` directory as zip
    - Deploy/update CloudFormation stack with `McpEndpoint` and `McpApiKey` parameters
    - Run `aws lambda update-function-code` to deploy real handler code after stack creation
    - Print skip message when `ENABLE_REST_API` is not set
    - Follow same pattern as the email ingestion step (Step 9)
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x] 4.2 Add REST API stack deletion to `teardown.sh`
    - Add a step to check if `contract-analyzer-rest-api` stack exists
    - Delete the stack and wait for completion if present
    - Print "not found" message if stack doesn't exist
    - Follow same pattern as the email ingestion teardown step
    - _Requirements: 8.1, 8.2_

- [x] 5. Final checkpoint - Ensure template validates and scripts are correct
  - Ensure all tests pass, ask the user if questions arise.
  - Confirm `rest_api_stack.yaml` validates with `aws cloudformation validate-template`
  - Confirm `deploy_all.sh` and `teardown.sh` changes follow existing patterns

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- The Lambda handler already exists — tasks 2.1–2.5 are modifications to the existing file
- The CloudFormation template follows the exact same structure as `email_ingestion_stack.yaml`
- Property tests use Python `hypothesis` library per the design document
- No test framework is currently configured; property tests require adding `hypothesis` to dev dependencies
- The ZipFile placeholder pattern means real code deploys via `aws lambda update-function-code` after stack creation

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["1.3", "2.2", "2.3"] },
    { "id": 3, "tasks": ["1.4", "2.4", "2.5"] },
    { "id": 4, "tasks": ["1.5", "2.6", "2.7"] },
    { "id": 5, "tasks": ["4.1", "4.2"] }
  ]
}
```
