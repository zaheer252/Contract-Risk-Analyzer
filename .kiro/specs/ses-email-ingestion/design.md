# Design Document: SES Email Ingestion Stack

## Overview

This design defines a standalone, optional CloudFormation stack (`email_ingestion_stack.yaml`) that provisions the complete SES email ingestion pipeline for contract risk analysis. The stack is fully self-contained — creating its own S3 bucket, Lambda function, SES receipt rules, IAM role, dead-letter queue, and CloudWatch log group — with zero dependencies on existing project stacks (`gateway_config.yaml`, `eks_cluster.yaml`, `dynamodb_table.yaml`, `api_and_email_stack.yaml`).

The Lambda function (`email_ingestion/lambda_handler.py`) already exists and handles email parsing, attachment extraction, MCP tool invocation, and reply composition. This design focuses on the infrastructure wrapping: how the CloudFormation template provisions and wires all resources, how the deployment scripts integrate the opt-in flag, and how the stack communicates DNS setup requirements to the operator via outputs.

The stack connects to the MCP server via the `McpEndpoint` parameter (defaulting to the internal Kubernetes service DNS), requiring no authentication for cluster-internal traffic. This keeps the email ingestion feature completely decoupled from the core platform.

## Architecture

```mermaid
graph TD
    subgraph "Email Ingestion Stack (email_ingestion_stack.yaml)"
        SES_Identity["AWS::SES::EmailIdentity<br/>(domain verification)"]
        RuleSet["AWS::SES::ReceiptRuleSet<br/>(contract-analyzer)"]
        Rule["AWS::SES::ReceiptRule<br/>(contract-intake)"]
        Bucket["AWS::S3::Bucket<br/>(contract-analyzer-emails-*)"]
        BucketPolicy["AWS::S3::BucketPolicy"]
        Lambda["AWS::Lambda::Function<br/>(contract-analyzer-email-prod)"]
        LambdaRole["AWS::IAM::Role"]
        LambdaPermission["AWS::Lambda::Permission<br/>(S3 invoke)"]
        DLQ["AWS::SQS::Queue<br/>(dead-letter)"]
        LogGroup["AWS::Logs::LogGroup"]
    end

    subgraph "External (Not in this stack)"
        MCP["MCP Server<br/>(EKS internal)"]
        Sender["Email Sender"]
    end

    Sender -->|"SMTP via MX record"| Rule
    Rule -->|"S3Action: store raw email"| Bucket
    Bucket -->|"s3:ObjectCreated notification"| Lambda
    Lambda -->|"HTTP POST /mcp"| MCP
    Lambda -->|"ses:SendEmail"| Sender
    Lambda -->|"On failure"| DLQ
    BucketPolicy -->|"Allow ses.amazonaws.com PutObject"| Bucket
    LambdaPermission -->|"Allow s3.amazonaws.com Invoke"| Lambda
    LambdaRole -->|"Attached to"| Lambda
    LogGroup -->|"Logs from"| Lambda
    SES_Identity -->|"Domain for"| Rule
    RuleSet -->|"Contains"| Rule
```

## Sequence Diagrams

### Email Receipt and Processing Flow

```mermaid
sequenceDiagram
    participant Sender as Email Sender
    participant SES as Amazon SES
    participant S3 as Email Bucket (S3)
    participant Lambda as Email Lambda
    participant MCP as MCP Server (EKS)
    participant DLQ as Dead-Letter Queue

    Sender->>SES: Send email to contracts@domain
    SES->>SES: Match receipt rule (contract-intake)
    SES->>SES: Verify TLS (reject if no STARTTLS)
    SES->>S3: S3Action: PUT incoming/{messageId}
    S3->>Lambda: S3 event notification (s3:ObjectCreated:*)
    Lambda->>S3: GetObject (download raw email)
    Lambda->>Lambda: Parse MIME, extract attachments
    
    alt No supported attachments
        Lambda->>Sender: Reply: "No analyzable documents"
    else Has attachments
        loop For each attachment
            Lambda->>MCP: POST tools/call (parse_document)
            MCP-->>Lambda: Extracted text
            Lambda->>MCP: POST tools/call (analyze_contract_risk)
            MCP-->>Lambda: Risk analysis result
        end
        Lambda->>Lambda: Format risk report
        Lambda->>Sender: Reply with risk report via SES
    end

    alt Lambda invocation fails
        Lambda->>DLQ: Message delivered after 2 retries
    end
```

### Stack Deployment Flow

```mermaid
sequenceDiagram
    participant Op as Operator
    participant Script as deploy_all.sh
    participant CFN as CloudFormation
    participant Stack as email_ingestion_stack.yaml

    Op->>Script: ENABLE_EMAIL_INGESTION=true ./deploy_all.sh
    Script->>Script: Check ENABLE_EMAIL_INGESTION flag
    
    alt Flag is set
        Script->>Script: Package Lambda (zip email_ingestion/)
        Script->>Script: Upload zip to S3 deployment bucket
        Script->>CFN: create-stack / update-stack
        CFN->>Stack: Provision resources
        Stack-->>CFN: Outputs (MX record, TXT record, DNS instructions)
        CFN-->>Script: Stack complete
        Script-->>Op: Display DNS configuration instructions
    else Flag not set
        Script-->>Op: Skip email ingestion (no error)
    end
```

## Components and Interfaces

### Component 1: CloudFormation Template (`email_ingestion_stack.yaml`)

**Purpose**: Single self-contained template that provisions all email ingestion resources.

**Parameters**:

```yaml
Parameters:
  EmailDomain:
    Type: String
    Default: example.com
    AllowedPattern: '.+\..+'  # Must contain at least one period
    ConstraintDescription: Domain must contain at least one period (e.g., example.com)
    
  EmailRecipient:
    Type: String
    Default: contracts
    
  McpEndpoint:
    Type: String
    Default: http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp
    
  ReplyFromAddress:
    Type: String
    Default: contracts@example.com
```

**Resource Dependency Graph**:

```mermaid
graph TD
    Role["EmailLambdaRole"]
    LogGroup["EmailLambdaLogGroup"]
    DLQ["DeadLetterQueue"]
    Lambda["EmailLambdaFunction"]
    Permission["EmailLambdaS3Permission"]
    Bucket["EmailBucket"]
    BucketPolicy["EmailBucketPolicy"]
    Identity["SESEmailIdentity"]
    RuleSet["SESReceiptRuleSet"]
    Rule["SESReceiptRule"]

    Role --> Lambda
    LogGroup --> Lambda
    DLQ --> Lambda
    Lambda --> Permission
    Lambda --> Bucket
    Permission --> Bucket
    BucketPolicy --> Bucket
    Identity --> Rule
    RuleSet --> Rule
    Bucket --> Rule
    Lambda --> Rule
```

**Responsibilities**:
- Provision all resources with correct dependency ordering
- Validate parameters (domain format)
- Output DNS configuration guidance
- Protect critical resources with DeletionPolicy: Retain

### Component 2: Email S3 Bucket

**Purpose**: Durable storage for raw incoming emails before and during processing.

**Interface** (CloudFormation resource properties):

```yaml
EmailBucket:
  Type: AWS::S3::Bucket
  Properties:
    BucketName: !Sub 'contract-analyzer-emails-${AWS::AccountId}-${AWS::Region}'
    BucketEncryption:
      ServerSideEncryptionConfiguration:
        - ServerSideEncryptionByDefault:
            SSEAlgorithm: AES256
    LifecycleConfiguration:
      Rules:
        - Id: DeleteOldEmails
          Status: Enabled
          ExpirationInDays: 30
    PublicAccessBlockConfiguration:
      BlockPublicAcls: true
      BlockPublicPolicy: true
      IgnorePublicAcls: true
      RestrictPublicBuckets: true
    NotificationConfiguration:
      LambdaConfigurations:
        - Event: 's3:ObjectCreated:*'
          Filter:
            S3Key:
              Rules:
                - Name: prefix
                  Value: 'incoming/'
          Function: !GetAtt EmailLambdaFunction.Arn
```

**Responsibilities**:
- Store raw MIME email objects under `incoming/` prefix
- Enforce AES-256 encryption at rest
- Auto-expire objects after 30 days
- Block all public access
- Trigger Lambda on object creation in `incoming/` prefix

### Component 3: S3 Bucket Policy

**Purpose**: Grant SES permission to write emails and enforce HTTPS-only access.

**Interface**:

```yaml
EmailBucketPolicy:
  Type: AWS::S3::BucketPolicy
  Properties:
    Bucket: !Ref EmailBucket
    PolicyDocument:
      Version: '2012-10-17'
      Statement:
        - Sid: AllowSESPuts
          Effect: Allow
          Principal:
            Service: ses.amazonaws.com
          Action: s3:PutObject
          Resource: !Sub '${EmailBucket.Arn}/incoming/*'
          Condition:
            StringEquals:
              'aws:SourceAccount': !Ref 'AWS::AccountId'
        - Sid: DenyInsecureTransport
          Effect: Deny
          Principal: '*'
          Action: 's3:*'
          Resource:
            - !GetAtt EmailBucket.Arn
            - !Sub '${EmailBucket.Arn}/*'
          Condition:
            Bool:
              'aws:SecureTransport': 'false'
```

**Responsibilities**:
- Allow only `ses.amazonaws.com` to PutObject, scoped to owning account
- Deny all non-HTTPS requests
- Scope PutObject to `incoming/*` prefix only

### Component 4: SES Receipt Rule Set and Rule

**Purpose**: Route incoming emails matching the configured recipient to S3 storage.

**Interface**:

```yaml
SESReceiptRuleSet:
  Type: AWS::SES::ReceiptRuleSet
  DeletionPolicy: Retain
  UpdateReplacePolicy: Retain
  Properties:
    RuleSetName: contract-analyzer

SESReceiptRule:
  Type: AWS::SES::ReceiptRule
  DependsOn:
    - EmailBucketPolicy
    - EmailLambdaS3Permission
  Properties:
    RuleSetName: !Ref SESReceiptRuleSet
    Rule:
      Name: contract-intake
      Enabled: true
      TlsPolicy: Require
      Recipients:
        - !Sub '${EmailRecipient}@${EmailDomain}'
      Actions:
        - S3Action:
            BucketName: !Ref EmailBucket
            ObjectKeyPrefix: 'incoming/'
```

**Responsibilities**:
- Create rule set `contract-analyzer` with DeletionPolicy: Retain
- Create rule `contract-intake` matching `<recipient>@<domain>`
- Require TLS on inbound connections (bounce non-TLS senders)
- Store emails in S3 with `incoming/` prefix via S3Action
- Rule set must be activated separately (noted in outputs)

**Design Decision — No Lambda_Action in Receipt Rule**:
The SES Receipt Rule only defines an S3Action. The Lambda is triggered via S3 event notification (not SES Lambda_Action). This is architecturally cleaner because:
1. S3 event notifications have built-in retry semantics
2. The email is guaranteed stored before Lambda executes
3. Lambda receives the S3 event with bucket/key (standard pattern)
4. Dead-letter queue integration works naturally with async Lambda invocation

### Component 5: Lambda Function

**Purpose**: Process incoming emails — extract attachments, call MCP tools, send reply.

**Interface**:

```yaml
EmailLambdaFunction:
  Type: AWS::Lambda::Function
  DependsOn: EmailLambdaLogGroup
  Properties:
    FunctionName: contract-analyzer-email-prod
    Runtime: python3.11
    Handler: lambda_handler.handler
    Code:
      S3Bucket: !Ref DeploymentBucket  # Or ZipFile for inline
      S3Key: email-ingestion/lambda.zip
    Role: !GetAtt EmailLambdaRole.Arn
    Timeout: 120
    MemorySize: 512
    DeadLetterConfig:
      TargetArn: !GetAtt DeadLetterQueue.Arn
    Environment:
      Variables:
        MCP_ENDPOINT: !Ref McpEndpoint
        EMAIL_BUCKET: !Ref EmailBucket
        REPLY_FROM: !Ref ReplyFromAddress
        AWS_REGION_NAME: !Ref 'AWS::Region'
```

**Lambda Packaging Approach**:
The deploy script zips the `email_ingestion/` directory contents and either:
- Uploads to an S3 bucket referenced by `Code.S3Bucket` / `Code.S3Key`
- Or uses inline `ZipFile` for the placeholder (with instructions to deploy real code)

For this design, we use a **hybrid approach**:
1. The CFN template uses `ZipFile` with a placeholder that delegates to the real handler
2. The deploy script uses `aws lambda update-function-code` with a zip from `email_ingestion/` after stack creation
3. This avoids needing a separate deployment S3 bucket while keeping the template self-contained

**Revised approach (simpler)**: Since the only dependency is `boto3` (already in Lambda runtime), the deploy script can:
1. `cd email_ingestion && zip -r /tmp/email_lambda.zip .`
2. After stack creation: `aws lambda update-function-code --function-name contract-analyzer-email-prod --zip-file fileb:///tmp/email_lambda.zip`

**Responsibilities**:
- Execute email processing logic from `email_ingestion/lambda_handler.py`
- Connect to MCP server via `McpEndpoint` environment variable
- Route failures to dead-letter queue
- Log to dedicated CloudWatch log group

### Component 6: IAM Role (Least-Privilege)

**Purpose**: Provide exactly the permissions the Lambda needs — nothing more.

**Interface**:

```yaml
EmailLambdaRole:
  Type: AWS::IAM::Role
  Properties:
    RoleName: contract-analyzer-email-lambda-role
    AssumeRolePolicyDocument:
      Version: '2012-10-17'
      Statement:
        - Effect: Allow
          Principal:
            Service: lambda.amazonaws.com
          Action: sts:AssumeRole
    Policies:
      - PolicyName: EmailLambdaPolicy
        PolicyDocument:
          Version: '2012-10-17'
          Statement:
            # Read emails from S3
            - Effect: Allow
              Action: s3:GetObject
              Resource: !Sub '${EmailBucket.Arn}/incoming/*'
            # Send reply emails via SES
            - Effect: Allow
              Action:
                - ses:SendEmail
                - ses:SendRawEmail
              Resource: !Sub 'arn:aws:ses:${AWS::Region}:${AWS::AccountId}:identity/${EmailDomain}'
            # Write to CloudWatch Logs
            - Effect: Allow
              Action:
                - logs:CreateLogGroup
                - logs:CreateLogStream
                - logs:PutLogEvents
              Resource: !Sub 'arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/contract-analyzer-email-prod:*'
            # Send to dead-letter queue
            - Effect: Allow
              Action: sqs:SendMessage
              Resource: !GetAtt DeadLetterQueue.Arn
```

**Responsibilities**:
- `s3:GetObject` scoped to `incoming/*` prefix only
- `ses:SendEmail` + `ses:SendRawEmail` scoped to domain identity ARN
- CloudWatch Logs scoped to the function's log group
- `sqs:SendMessage` scoped to the single dead-letter queue
- No other permissions (no managed policies)

### Component 7: Dead-Letter Queue (SQS)

**Purpose**: Capture Lambda invocation failures for investigation and retry.

**Interface**:

```yaml
DeadLetterQueue:
  Type: AWS::SQS::Queue
  Properties:
    QueueName: contract-analyzer-email-dlq
    MessageRetentionPeriod: 1209600  # 14 days
    VisibilityTimeout: 300
    KmsMasterKeyId: alias/aws/sqs
```

**Responsibilities**:
- Receive messages when Lambda fails after 2 async retry attempts
- Retain messages for 14 days for investigation
- Encrypt messages at rest with AWS-managed SQS key

### Component 8: Lambda Permission for S3

**Purpose**: Allow S3 to invoke the Lambda function on object creation events.

**Interface**:

```yaml
EmailLambdaS3Permission:
  Type: AWS::Lambda::Permission
  Properties:
    FunctionName: !Ref EmailLambdaFunction
    Action: lambda:InvokeFunction
    Principal: s3.amazonaws.com
    SourceAccount: !Ref 'AWS::AccountId'
    SourceArn: !GetAtt EmailBucket.Arn
```

**Responsibilities**:
- Grant `s3.amazonaws.com` permission to invoke the Lambda
- Scope to the specific bucket ARN
- Restrict to the owning AWS account via SourceAccount

### Component 9: CloudWatch Log Group

**Purpose**: Dedicated log group with 14-day retention for Lambda execution logs.

**Interface**:

```yaml
EmailLambdaLogGroup:
  Type: AWS::Logs::LogGroup
  DeletionPolicy: Retain
  UpdateReplacePolicy: Retain
  Properties:
    LogGroupName: /aws/lambda/contract-analyzer-email-prod
    RetentionInDays: 14
```

### Component 10: SES Email Identity

**Purpose**: Register the domain with SES for verification and email receiving.

**Interface**:

```yaml
SESEmailIdentity:
  Type: AWS::SES::EmailIdentity
  Properties:
    EmailIdentity: !Ref EmailDomain
```

## Data Models

### CloudFormation Parameters

| Parameter | Type | Default | Validation |
|-----------|------|---------|------------|
| `EmailDomain` | String | `example.com` | `AllowedPattern: '.+\..+'` (must contain period) |
| `EmailRecipient` | String | `contracts` | None |
| `McpEndpoint` | String | `http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp` | None |
| `ReplyFromAddress` | String | `contracts@example.com` | None |

### Stack Outputs

| Output Key | Value | Export Name |
|------------|-------|-------------|
| `MXRecord` | `10 inbound-smtp.${AWS::Region}.amazonaws.com` | — |
| `TXTRecordName` | `_amazonses.${EmailDomain}` | — |
| `TXTRecordValue` | (from SES identity verification token attribute) | — |
| `ReceiptRuleSetName` | `contract-analyzer` | `${AWS::StackName}-ReceiptRuleSetName` |
| `ReceiptRuleName` | `contract-intake` | `${AWS::StackName}-ReceiptRuleName` |
| `EmailBucketName` | Bucket name | — |
| `EmailLambdaArn` | Lambda function ARN | — |
| `DNSInstructions` | Multi-line string with MX, TXT, and activation steps | — |

### S3 Object Key Pattern

```
incoming/{ses-message-id}
```

SES assigns a unique message ID to each received email, used as the S3 object key suffix under the `incoming/` prefix.

## Error Handling

### Error Scenario 1: Lambda Fails to Download Email from S3

**Condition**: S3 GetObject call raises an exception (permission error, object deleted, network issue)
**Response**: Lambda logs structured error with bucket, key, and error details; raises exception
**Recovery**: Lambda service marks invocation as failed; retries up to 2 times; on exhaustion, sends to DLQ

### Error Scenario 2: MCP Endpoint Unreachable

**Condition**: HTTP request to MCP endpoint times out (60s) or returns connection error / HTTP 5xx
**Response**: Lambda logs the connection error and S3 key; raises exception
**Recovery**: Lambda service retries (2 attempts max); on exhaustion, sends to DLQ

### Error Scenario 3: No Supported Attachments

**Condition**: Email contains no PDF, DOCX, DOC, TXT, TEXT, or MD attachments
**Response**: Lambda sends reply to sender indicating no analyzable documents found
**Recovery**: Not an error — graceful handling, no DLQ delivery

### Error Scenario 4: Individual Attachment Analysis Fails

**Condition**: MCP `parse_document` or `analyze_contract_risk` returns error for one attachment
**Response**: Lambda includes error message for that attachment in the report; continues processing remaining
**Recovery**: Partial success — report is still sent with available results

### Error Scenario 5: Non-TLS Email Sender

**Condition**: Sending server does not support STARTTLS
**Response**: SES receipt rule bounces the email (TlsPolicy: Require); email never reaches S3
**Recovery**: Sender must retry with TLS-capable server

### Error Scenario 6: Stack Deployment with Invalid Domain

**Condition**: `EmailDomain` parameter fails AllowedPattern validation
**Response**: CloudFormation rejects the template before any resource creation begins
**Recovery**: Operator corrects the parameter value and re-deploys

## Testing Strategy

### Unit Testing Approach

Since the Lambda handler already exists (`email_ingestion/lambda_handler.py`), unit tests focus on:
- Attachment extraction from MIME messages (various formats, edge cases)
- Report formatting logic
- Error handling paths (missing attachments, MCP failures)
- Reply composition (subject format, body structure)

### Integration Testing Approach

1. **Stack Deployment Test**: Deploy the template to a test account and verify all resources created
2. **End-to-End Test**: Send test email → verify S3 storage → verify Lambda invocation → verify reply
3. **DLQ Test**: Trigger Lambda with invalid S3 key → verify message appears in DLQ

### CloudFormation Validation

- `aws cloudformation validate-template --template-body file://email_ingestion_stack.yaml`
- Verify no cross-stack references exist (grep for `Fn::ImportValue`)
- Verify all resource ARNs are self-referencing (no hardcoded external ARNs)

## Security Considerations

### Principle of Least Privilege

The IAM role grants exactly four permission sets:
1. `s3:GetObject` on `incoming/*` only — cannot read other prefixes or write
2. `ses:SendEmail` / `ses:SendRawEmail` scoped to the verified domain identity — cannot send from other identities
3. CloudWatch Logs actions scoped to the function's own log group
4. `sqs:SendMessage` to the single DLQ — cannot interact with other queues

### Transport Security

- SES receipt rule enforces TLS (bounces non-TLS senders)
- S3 bucket policy denies non-HTTPS requests
- S3 bucket blocks all public access

### Encryption

- S3 objects encrypted at rest (AES-256)
- SQS messages encrypted at rest (AWS-managed KMS key)

### Isolation

- No VPC attachment needed (Lambda connects to MCP via public-facing K8s service or internal DNS depending on networking)
- No cross-stack resource sharing
- Dedicated IAM role, bucket, queue, and log group

## Performance Considerations

- **Lambda Timeout**: 120 seconds (allows 60s MCP timeout + processing overhead)
- **Lambda Memory**: 512 MB (sufficient for MIME parsing of typical emails with attachments)
- **S3 Lifecycle**: 30-day expiration prevents unbounded storage growth
- **DLQ Retention**: 14 days provides adequate investigation window
- **Lambda Async Retry**: 2 retries before DLQ delivery (standard for event-driven Lambda)

## Dependencies

| Dependency | Type | Notes |
|------------|------|-------|
| `boto3` | Runtime (Lambda) | Included in Python 3.11 Lambda runtime |
| Python `email` stdlib | Runtime (Lambda) | MIME parsing, included in runtime |
| Python `json` stdlib | Runtime (Lambda) | MCP JSON-RPC communication |
| Python `urllib.request` stdlib | Runtime (Lambda) | HTTP calls to MCP (no external HTTP lib needed) |
| MCP Server | External service | Must be reachable at `McpEndpoint` URL |
| SES service | AWS service | Must be enabled in eu-north-1, domain must be verified |

## deploy_all.sh Integration

### Opt-In Logic

Add a new optional step after the existing Step 8 (verification):

```bash
# ============================================================
# STEP 9 (Optional): Deploy Email Ingestion Stack
# ============================================================
if [ "${ENABLE_EMAIL_INGESTION}" = "true" ]; then
    echo -e "${BLUE}[9/9] Deploying Email Ingestion stack...${NC}"
    
    # Package Lambda code
    cd email_ingestion
    zip -r /tmp/email_lambda.zip . > /dev/null 2>&1
    cd ..
    
    # Deploy or update stack
    STACK_NAME="contract-analyzer-email-ingestion"
    if aws cloudformation describe-stacks --stack-name ${STACK_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
        aws cloudformation update-stack \
          --stack-name ${STACK_NAME} \
          --template-body file://email_ingestion_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --region ${AWS_REGION} 2>/dev/null || true
    else
        aws cloudformation create-stack \
          --stack-name ${STACK_NAME} \
          --template-body file://email_ingestion_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --region ${AWS_REGION}
    fi
    
    aws cloudformation wait stack-create-complete \
      --stack-name ${STACK_NAME} \
      --region ${AWS_REGION} 2>/dev/null || \
    aws cloudformation wait stack-update-complete \
      --stack-name ${STACK_NAME} \
      --region ${AWS_REGION} 2>/dev/null || true
    
    # Deploy Lambda code
    aws lambda update-function-code \
      --function-name contract-analyzer-email-prod \
      --zip-file fileb:///tmp/email_lambda.zip \
      --region ${AWS_REGION} > /dev/null 2>&1
    
    echo -e "${GREEN}  ✓ Email ingestion stack deployed${NC}"
    
    # Show DNS instructions
    aws cloudformation describe-stacks --stack-name ${STACK_NAME} --region ${AWS_REGION} \
      --query "Stacks[0].Outputs[?OutputKey=='DNSInstructions'].OutputValue" --output text
    
    rm -f /tmp/email_lambda.zip
else
    echo -e "${YELLOW}  ⓘ Email ingestion skipped (set ENABLE_EMAIL_INGESTION=true to enable)${NC}"
fi
```

### Key Behaviors

- **Flag absent/empty**: Skip silently, no error, no warning clutter
- **Flag set to `true`**: Package Lambda, deploy/update stack, deploy code, show DNS instructions
- **No dependency on other steps**: Can be deployed independently of MCP server status

## teardown.sh Integration

### Opt-In Deletion Logic

Add between existing step 4 and step 5:

```bash
# ============================================================
# STEP 4.7: Delete Email Ingestion stack (if exists)
# ============================================================
echo -e "${BLUE}[4.7/8] Deleting Email Ingestion stack (if present)...${NC}"

EMAIL_STACK="contract-analyzer-email-ingestion"
if aws cloudformation describe-stacks --stack-name ${EMAIL_STACK} --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name ${EMAIL_STACK} \
      --region ${AWS_REGION}
    
    aws cloudformation wait stack-delete-complete \
      --stack-name ${EMAIL_STACK} \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ Email ingestion stack deleted${NC}"
else
    echo -e "${GREEN}  ✓ Email ingestion stack not found (was not deployed)${NC}"
fi
```

### Key Behaviors

- **Stack exists**: Delete it (note: SES Receipt Rule Set has DeletionPolicy: Retain, so it survives)
- **Stack does not exist**: Skip silently with informational message
- **No flag required**: Teardown always attempts cleanup if stack is present

## CloudFormation Resource Summary

| Logical ID | Type | DeletionPolicy | Purpose |
|------------|------|----------------|---------|
| `SESReceiptRuleSet` | `AWS::SES::ReceiptRuleSet` | Retain | Email routing rule container |
| `SESReceiptRule` | `AWS::SES::ReceiptRule` | Delete | Route emails to S3 |
| `SESEmailIdentity` | `AWS::SES::EmailIdentity` | Delete | Domain verification |
| `EmailBucket` | `AWS::S3::Bucket` | Delete | Raw email storage |
| `EmailBucketPolicy` | `AWS::S3::BucketPolicy` | Delete | SES write + HTTPS enforcement |
| `EmailLambdaFunction` | `AWS::Lambda::Function` | Delete | Email processing |
| `EmailLambdaRole` | `AWS::IAM::Role` | Delete | Lambda execution role |
| `EmailLambdaS3Permission` | `AWS::Lambda::Permission` | Delete | S3 → Lambda invoke |
| `DeadLetterQueue` | `AWS::SQS::Queue` | Delete | Failed invocation capture |
| `EmailLambdaLogGroup` | `AWS::Logs::LogGroup` | Retain | Execution logs |

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do.*

### Property 1: Stack Independence

For any deployment state of the core platform (MCP server, API Gateway, EKS, DynamoDB), the Email_Ingestion_Stack SHALL deploy, update, and delete without referencing or affecting any other CloudFormation stack's resources.

**Validates: Requirements 10.3, 10.8, 11.2**

### Property 2: Least-Privilege IAM Completeness

For any valid Lambda execution path (successful processing, S3 read failure, MCP timeout, SES send), the IAM role permissions SHALL be sufficient to complete the operation without `AccessDenied` errors, AND no additional permissions beyond the four defined scopes (S3 GetObject, SES Send, Logs, SQS) SHALL be present.

**Validates: Requirements 9.1, 9.2, 9.4, 9.6**

### Property 3: Bucket Policy Denies All Public and Non-HTTPS Access

For any request to the Email_Bucket, if the request does not use HTTPS transport OR originates from a public (anonymous) principal, the request SHALL be denied.

**Validates: Requirements 3.5, 9.7**

### Property 4: S3 Event Notification Scope

For any object created in the Email_Bucket, the Lambda SHALL be invoked if and only if the object key starts with the prefix `incoming/`.

**Validates: Requirements 4.1, 4.5**

### Property 5: TLS Enforcement on Inbound Email

For any inbound SMTP connection to the SES receipt rule, if the sending server does not support STARTTLS, the email SHALL be bounced and SHALL NOT be stored in S3.

**Validates: Requirements 2.6, 9.5**

### Property 6: DLQ Delivery on Lambda Failure

For any Lambda invocation that raises an unhandled exception, after the standard 2 async retries are exhausted, the failure record SHALL be delivered to the dead-letter queue.

**Validates: Requirements 8.1, 8.5**

### Property 7: Template Parameter Validation

For any `EmailDomain` value that does not contain at least one period character, the CloudFormation template SHALL reject deployment before resource creation begins.

**Validates: Requirements 5.5, 10.7**

### Property 8: Deploy Script Opt-In Isolation

For any execution of `deploy_all.sh` where `ENABLE_EMAIL_INGESTION` is not set to `true`, no email ingestion resources SHALL be created or modified, and the script SHALL exit successfully without email-related errors.

**Validates: Requirements 10.9, 11.8**
