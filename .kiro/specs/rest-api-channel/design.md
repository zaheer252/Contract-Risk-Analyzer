# Design Document: REST API Channel

## Overview

The REST API Channel exposes a programmatic HTTP endpoint for submitting contracts to the Contract Risk Analyzer. It follows the same standalone, optional stack pattern established by `email_ingestion_stack.yaml` — a single CloudFormation template (`rest_api_stack.yaml`) that provisions all resources with zero cross-stack dependencies.

The request flow is:

```
Caller → API Gateway (x-api-key auth) → Lambda → MCP Server (EKS) → Response
```

The Lambda handler already exists at `api_gateway/lambda_handler.py` using only stdlib modules. The design adds SSE response parsing, MCP API key forwarding, optional DynamoDB persistence, and the surrounding CloudFormation infrastructure.

## Architecture

```mermaid
flowchart TD
    subgraph "REST API Stack (rest_api_stack.yaml)"
        APIGW[API Gateway REST API]
        APIKey[API Key + Usage Plan]
        Lambda[Lambda Function<br/>api_gateway/lambda_handler.py]
        DLQ[SQS Dead-Letter Queue]
        LogGroup[CloudWatch Log Group]
        IAMRole[IAM Execution Role]
    end

    subgraph "External (pre-existing)"
        MCP[MCP Server on EKS<br/>:8000/mcp]
        DDB[(DynamoDB<br/>contract-risk-analyses)]
    end

    Caller([Caller]) -->|POST /analyze<br/>x-api-key| APIGW
    Caller -->|GET /health| APIGW
    APIGW --> Lambda
    Lambda -->|HTTP POST + SSE parse<br/>X-API-Key header| MCP
    Lambda -.->|PutItem (optional)| DDB
    Lambda -.->|On failure| DLQ
    Lambda --> LogGroup
    APIKey -->|Authenticates| APIGW
```

### Design Decisions

1. **Standalone stack** — No `Fn::ImportValue` or cross-stack references. The MCP endpoint and API key are passed as parameters, keeping the stack fully independent.
2. **Inline placeholder code** — The CFN template includes a placeholder Lambda handler (like the email stack). Real code is deployed via `aws lambda update-function-code` after stack creation.
3. **Conditional DynamoDB** — A `Condition` controls whether DynamoDB IAM permissions are attached, matching the pattern of `CreateSESIdentity` in the email stack.
4. **stdlib-only Lambda** — No external dependencies (no boto3 layer needed since it's available in the Lambda runtime), keeping deployment simple as a zip of the `api_gateway/` directory.

## Components and Interfaces

### 1. CloudFormation Template (`rest_api_stack.yaml`)

**Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `McpEndpoint` | String | `http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp` | MCP server URL |
| `McpApiKey` | String (NoEcho) | *(empty)* | API key for MCP X-API-Key header |
| `EnableDynamoDB` | String | `true` | Enable DynamoDB persistence (`true`/`false`) |
| `DynamoDBTableName` | String | `contract-risk-analyses` | Target DynamoDB table |

**Conditions:**

| Condition | Expression |
|-----------|-----------|
| `ShouldEnableDynamoDB` | `EnableDynamoDB == 'true'` |

**Resources (in creation order):**

| Resource | Type | Purpose |
|----------|------|---------|
| `DeadLetterQueue` | `AWS::SQS::Queue` | Captures failed Lambda invocations |
| `ApiLambdaLogGroup` | `AWS::Logs::LogGroup` | Lambda execution logs (14-day retention) |
| `ApiLambdaRole` | `AWS::IAM::Role` | Least-privilege execution role |
| `ApiLambdaFunction` | `AWS::Lambda::Function` | Contract analysis handler |
| `ApiLambdaPermission` | `AWS::Lambda::Permission` | Allow API Gateway to invoke Lambda |
| `RestApi` | `AWS::ApiGateway::RestApi` | The REST API definition |
| `AnalyzeResource` | `AWS::ApiGateway::Resource` | `/analyze` path |
| `HealthResource` | `AWS::ApiGateway::Resource` | `/health` path |
| `AnalyzePostMethod` | `AWS::ApiGateway::Method` | POST /analyze (proxy, apiKeyRequired: true) |
| `AnalyzeOptionsMethod` | `AWS::ApiGateway::Method` | OPTIONS /analyze (MOCK integration) |
| `HealthGetMethod` | `AWS::ApiGateway::Method` | GET /health (proxy, apiKeyRequired: false) |
| `HealthOptionsMethod` | `AWS::ApiGateway::Method` | OPTIONS /health (MOCK integration) |
| `ApiDeployment` | `AWS::ApiGateway::Deployment` | Deployment artifact |
| `ProdStage` | `AWS::ApiGateway::Stage` | `prod` stage with logging |
| `ApiKey` | `AWS::ApiGateway::ApiKey` | Client authentication key |
| `UsagePlan` | `AWS::ApiGateway::UsagePlan` | Rate limiting (10 rps, burst 20, quota 1000/day) |
| `UsagePlanKey` | `AWS::ApiGateway::UsagePlanKey` | Associates API key with usage plan |

**Outputs:**

| Output | Value |
|--------|-------|
| `ApiEndpointUrl` | `https://{RestApi}.execute-api.{Region}.amazonaws.com/prod` |
| `ApiKeyId` | API key ID (use `aws apigateway get-api-key --include-value` to retrieve) |
| `ApiKeyValue` | The API key value (for convenience during development) |
| `LambdaFunctionArn` | Lambda function ARN |
| `DeadLetterQueueUrl` | SQS DLQ URL |

### 2. API Gateway Configuration

**REST API structure:**

```
/ (root)
├── /analyze
│   ├── POST   → Lambda proxy integration (apiKeyRequired: true)
│   └── OPTIONS → MOCK integration (CORS preflight, no auth)
└── /health
    ├── GET    → Lambda proxy integration (apiKeyRequired: false)
    └── OPTIONS → MOCK integration (CORS preflight, no auth)
```

**CORS MOCK Integration (OPTIONS methods):**

```yaml
Integration:
  Type: MOCK
  RequestTemplates:
    application/json: '{"statusCode": 200}'
  IntegrationResponses:
    - StatusCode: 200
      ResponseParameters:
        method.response.header.Access-Control-Allow-Headers: "'Content-Type,x-api-key'"
        method.response.header.Access-Control-Allow-Methods: "'POST,GET,OPTIONS'"
        method.response.header.Access-Control-Allow-Origin: "'*'"
```

**Usage Plan throttling:**

- Rate: 10 requests/second
- Burst: 20 requests
- Quota: 1000 requests/day per key

### 3. IAM Role (Least-Privilege)

```yaml
Policies:
  - PolicyName: ApiLambdaPolicy
    PolicyDocument:
      Statement:
        # CloudWatch Logs
        - Effect: Allow
          Action:
            - logs:CreateLogGroup
            - logs:CreateLogStream
            - logs:PutLogEvents
          Resource: !Sub 'arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/contract-analyzer-api-prod:*'
        # Dead-Letter Queue
        - Effect: Allow
          Action: sqs:SendMessage
          Resource: !GetAtt DeadLetterQueue.Arn
        # DynamoDB (conditional)
        - !If
          - ShouldEnableDynamoDB
          - Effect: Allow
            Action:
              - dynamodb:PutItem
            Resource: !Sub 'arn:aws:dynamodb:${AWS::Region}:${AWS::AccountId}:table/${DynamoDBTableName}'
          - !Ref 'AWS::NoValue'
```

### 4. Lambda Handler Updates

The existing `lambda_handler.py` needs these modifications:

**a) MCP API key forwarding:**

```python
MCP_API_KEY = os.environ.get("MCP_API_KEY", "")

# In _call_mcp_tool():
headers = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}
if MCP_API_KEY:
    headers["X-API-Key"] = MCP_API_KEY
```

**b) SSE response parsing:**

The MCP server returns Server-Sent Events format. The handler must parse the SSE stream to extract JSON-RPC results:

```python
def _parse_sse_response(raw_body: str) -> dict:
    """Parse SSE-formatted response from MCP server.
    
    SSE format:
      event: message
      data: {"jsonrpc":"2.0","id":1,"result":{...}}
    """
    for line in raw_body.split('\n'):
        if line.startswith('data: '):
            json_str = line[6:]  # Strip 'data: ' prefix
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                continue
    # Fallback: try parsing entire body as JSON (non-SSE response)
    return json.loads(raw_body)
```

**c) DynamoDB persistence (optional):**

```python
ENABLE_DYNAMODB = os.environ.get("ENABLE_DYNAMODB", "false").lower() == "true"
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE_NAME", "contract-risk-analyses")

def _store_result(filename, contract_type, result):
    """Store analysis result in DynamoDB (non-blocking)."""
    if not ENABLE_DYNAMODB:
        return
    try:
        import boto3
        dynamodb = boto3.resource('dynamodb')
        table = dynamodb.Table(DYNAMODB_TABLE)
        table.put_item(Item={
            'analysis_id': f"api-{context.aws_request_id}",
            'timestamp': datetime.utcnow().isoformat(),
            'channel': 'rest-api',
            'filename': filename,
            'contract_type': contract_type,
            'result': result,
        })
    except Exception as e:
        print(f"[WARN] DynamoDB write failed (non-blocking): {e}")
```

**d) HTTP 502 for unreachable MCP server:**

Update the error handling in `_call_mcp_tool` to distinguish connection failures (502) from tool errors (422).

### 5. Deploy Script Integration

**`deploy_all.sh` addition (after email ingestion section):**

```bash
# STEP 10 (Optional): Deploy REST API Stack
if [ "${ENABLE_REST_API}" = "true" ]; then
    echo -e "${BLUE}[10/10] Deploying REST API stack...${NC}"

    MCP_API_KEY="${MCP_API_KEY:-contract-analyzer-2024-secure-key}"
    REST_API_STACK_NAME="contract-analyzer-rest-api"

    # Package Lambda code
    cd api_gateway && zip -r /tmp/api_lambda.zip . > /dev/null 2>&1 && cd ..

    STACK_PARAMS="ParameterKey=McpEndpoint,ParameterValue=${MCP_URL}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=McpApiKey,ParameterValue=${MCP_API_KEY}"

    # Deploy or update CloudFormation stack
    if aws cloudformation describe-stacks --stack-name ${REST_API_STACK_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
        aws cloudformation update-stack ... || true
    else
        aws cloudformation create-stack \
          --stack-name ${REST_API_STACK_NAME} \
          --template-body file://rest_api_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --parameters ${STACK_PARAMS} \
          --region ${AWS_REGION}
        aws cloudformation wait stack-create-complete ...
    fi

    # Deploy Lambda code
    aws lambda update-function-code \
      --function-name contract-analyzer-api-prod \
      --zip-file fileb:///tmp/api_lambda.zip \
      --region ${AWS_REGION}

    rm -f /tmp/api_lambda.zip
else
    echo -e "${YELLOW}  ⓘ REST API skipped (set ENABLE_REST_API=true to enable)${NC}"
fi
```

**`teardown.sh` addition:**

```bash
# Delete REST API stack (if present)
if aws cloudformation describe-stacks --stack-name contract-analyzer-rest-api --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack --stack-name contract-analyzer-rest-api --region ${AWS_REGION}
    aws cloudformation wait stack-delete-complete --stack-name contract-analyzer-rest-api --region ${AWS_REGION}
fi
```

## Data Models

### Request Payload (POST /analyze)

```json
{
  "filename": "contract.pdf",
  "content": "<base64-encoded-content>",
  "contract_type": "vendor"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `filename` | string | Yes | File name with extension (.pdf, .docx, .txt, .md) |
| `content` | string | Yes | Base64-encoded binary or plain text content |
| `contract_type` | string | No | One of: `general`, `vendor`, `saas`, `nda`, `employment`, `lease`. Default: `general` |

### Success Response (HTTP 200)

```json
{
  "filename": "contract.pdf",
  "contract_type": "vendor",
  "document": {
    "format": "pdf",
    "char_count": 15432
  },
  "risk_analysis": {
    "overall_risk": "medium",
    "risk_factors": [...],
    "recommendations": [...]
  },
  "summary": "This vendor agreement covers..."
}
```

### Error Responses

| Status | Condition | Body |
|--------|-----------|------|
| 400 | Invalid JSON or missing fields | `{"error": "...", "required": {...}}` |
| 403 | Missing/invalid API key | API Gateway default forbidden response |
| 405 | Wrong HTTP method | `{"error": "Method not allowed. Use POST /analyze"}` |
| 422 | Parse failure or no text extracted | `{"error": "...", "details": {...}}` |
| 429 | Rate limit exceeded | API Gateway throttle response |
| 502 | MCP server unreachable | `{"error": "Analysis service unavailable", "details": "..."}` |

### DynamoDB Item (when enabled)

```json
{
  "analysis_id": "api-<request-id>",
  "timestamp": "2024-01-15T10:30:00.000Z",
  "channel": "rest-api",
  "filename": "contract.pdf",
  "contract_type": "vendor",
  "result": { ... }
}
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: File extension determines encoding

*For any* filename string, the encoding decision SHALL be determined solely by the file extension: extensions `.txt`, `.text`, or `.md` produce encoding `"text"`, and all other extensions (including `.pdf`, `.docx`, and unknown extensions) produce encoding `"base64"`.

**Validates: Requirements 2.6, 2.7**

### Property 2: Invalid JSON always produces HTTP 400

*For any* string that is not valid JSON, submitting it as the request body to the Lambda handler SHALL return a response with `statusCode` 400 and a body containing an `error` field with parsing information.

**Validates: Requirements 2.4**

### Property 3: Valid document triggers complete MCP pipeline

*For any* valid request payload (containing non-empty `filename` and `content` fields), when the MCP server is reachable, the Lambda handler SHALL call `parse_document` first, and if parsing succeeds with non-empty text, SHALL subsequently call both `analyze_contract_risk` and `summarize_text` with the extracted text.

**Validates: Requirements 3.1, 3.2, 3.3**

### Property 4: Successful analysis produces correctly structured response

*For any* valid request that completes analysis successfully (MCP server reachable, parsing returns text, analysis and summary succeed), the response SHALL have `statusCode` 200 and the body SHALL contain exactly the fields: `filename`, `contract_type`, `document` (with `format` and `char_count` sub-fields), `risk_analysis`, and `summary`.

**Validates: Requirements 4.1, 2.1**

### Property 5: All responses include standard headers

*For any* request to the Lambda handler (regardless of path, method, payload validity, or processing outcome), every response SHALL include the headers `Content-Type: application/json` and `Access-Control-Allow-Origin: *`.

**Validates: Requirements 4.2, 4.3, 7.4**

### Property 6: DynamoDB failure is non-blocking

*For any* valid request that completes MCP analysis successfully, if DynamoDB persistence is enabled but the DynamoDB write fails with any error, the Lambda handler SHALL still return HTTP 200 with the complete analysis results to the caller.

**Validates: Requirements 9.5**

## Error Handling

| Error Scenario | Handler Behavior | HTTP Status |
|----------------|-----------------|-------------|
| Malformed JSON body | Return immediately with parsing error | 400 |
| Missing `filename` or `content` | Return with required fields hint | 400 |
| Invalid HTTP method | Return method not allowed | 405 |
| MCP server unreachable (connection refused, timeout, DNS failure) | Return service unavailable error | 502 |
| `parse_document` returns error status | Return parse failure details | 422 |
| `parse_document` returns empty text | Return "no text extracted" error | 422 |
| Individual MCP tool HTTP error (server reachable) | Return tool failure details | 422 |
| DynamoDB write failure | Log warning, still return results | 200 (non-blocking) |
| Lambda invocation failure | Message sent to DLQ | N/A (async) |

**Error propagation strategy:**
- MCP connectivity errors bubble up as HTTP 502 (bad gateway)
- MCP tool-level errors bubble up as HTTP 422 (unprocessable)
- DynamoDB errors are swallowed (logged, non-blocking)
- All error responses maintain CORS headers

## Testing Strategy

### Unit Tests (Example-Based)

Test specific scenarios with mocked MCP responses:

- Health endpoint returns correct JSON structure
- OPTIONS requests return CORS headers
- Missing filename → 400
- Missing content → 400
- Unsupported HTTP method → 405
- MCP unreachable → 502
- Empty extracted text → 422
- Valid contract_type enum values accepted
- Default contract_type is "general"

### Property-Based Tests

Use `hypothesis` (Python PBT library) with minimum 100 iterations per property:

| Property | Generator Strategy |
|----------|-------------------|
| P1: Encoding detection | Random filenames with various extensions |
| P2: Invalid JSON → 400 | Random non-JSON strings (binary, partial JSON, XML) |
| P3: MCP pipeline | Random valid payloads with mocked MCP |
| P4: Response structure | Random valid payloads with mocked successful MCP responses |
| P5: Standard headers | Random requests (valid/invalid/edge cases) |
| P6: DynamoDB non-blocking | Random payloads with DynamoDB mock raising exceptions |

Each test tagged with: `# Feature: rest-api-channel, Property {N}: {description}`

### Integration Tests

Post-deployment verification (1-3 examples each):

- POST /analyze with valid PDF → 200 with full analysis
- POST /analyze without x-api-key → 403
- GET /health without x-api-key → 200
- OPTIONS /analyze → CORS headers
- Exceed rate limit → 429

### CloudFormation Validation

- `aws cloudformation validate-template` passes
- No `Fn::ImportValue` references exist (standalone verification)
- Stack deploys and deletes cleanly in a test account
