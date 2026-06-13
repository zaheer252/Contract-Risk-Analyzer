# Implementation Plan: SES Email Ingestion Stack

## Overview

This plan implements the standalone, optional SES email ingestion CloudFormation stack (`email_ingestion_stack.yaml`) and integrates it with the existing deployment/teardown scripts. The Lambda handler already exists — the main work is creating the CloudFormation template with all resources (S3 bucket, SES rules, IAM role, DLQ, log group, Lambda), updating the Lambda for proper error propagation, and wiring the opt-in deployment flag into `deploy_all.sh` and `teardown.sh`.

## Tasks

- [x] 1. Create CloudFormation template with parameters and core resources
  - [x] 1.1 Create `email_ingestion_stack.yaml` at project root with Parameters section, SES resources, and S3 bucket
    - Define `EmailDomain` (AllowedPattern: `.+\..+`), `EmailRecipient`, `McpEndpoint`, and `ReplyFromAddress` parameters
    - Create `AWS::SES::EmailIdentity` resource for domain verification
    - Create `AWS::SES::ReceiptRuleSet` (`contract-analyzer`) with DeletionPolicy: Retain and UpdateReplacePolicy: Retain
    - Create `AWS::S3::Bucket` with AES-256 encryption, 30-day lifecycle, PublicAccessBlock (all true), and S3 event notification for `incoming/` prefix
    - Create `AWS::S3::BucketPolicy` with SES PutObject permission (scoped to `incoming/*`, conditioned on SourceAccount) and HTTPS-only deny statement
    - _Requirements: 1.1, 1.2, 1.4, 2.1, 3.1, 3.2, 3.3, 3.4, 3.5, 5.3, 9.3, 9.7, 10.1, 10.2, 10.7_

  - [x] 1.2 Add Lambda function, IAM role, DLQ, log group, and permissions to the template
    - Create `AWS::SQS::Queue` (DLQ) with 14-day retention and KMS encryption
    - Create `AWS::Logs::LogGroup` with 14-day retention, DeletionPolicy: Retain
    - Create `AWS::IAM::Role` with least-privilege policies: s3:GetObject on `incoming/*`, ses:SendEmail/SendRawEmail on domain identity ARN, logs actions scoped to log group, sqs:SendMessage to DLQ ARN
    - Create `AWS::Lambda::Function` with Python 3.11 runtime, ZipFile placeholder handler, 120s timeout, 512MB memory, DeadLetterConfig pointing to DLQ, environment variables (MCP_ENDPOINT, EMAIL_BUCKET, REPLY_FROM, AWS_REGION_NAME)
    - Create `AWS::Lambda::Permission` allowing `s3.amazonaws.com` to invoke Lambda, scoped to bucket ARN and SourceAccount
    - Ensure DependsOn ordering: LogGroup → Lambda, Lambda+Permission → Bucket notification
    - _Requirements: 4.1, 4.2, 4.3, 4.5, 8.1, 8.4, 9.1, 9.2, 9.4, 9.6, 10.3_

  - [x] 1.3 Add SES Receipt Rule and Stack Outputs to the template
    - Create `AWS::SES::ReceiptRule` (`contract-intake`) with TlsPolicy: Require, recipient condition `${EmailRecipient}@${EmailDomain}`, S3Action with `incoming/` prefix
    - Add DependsOn: EmailBucketPolicy, EmailLambdaS3Permission
    - Add Outputs: MXRecord (`10 inbound-smtp.${AWS::Region}.amazonaws.com`), TXTRecordName (`_amazonses.${EmailDomain}`), ReceiptRuleSetName (exported), ReceiptRuleName (exported), EmailBucketName, EmailLambdaArn, DNSInstructions (multi-line)
    - _Requirements: 1.1, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 5.1, 5.2, 5.4, 9.5, 10.4_

- [x] 2. Update Lambda handler for proper error propagation
  - [x] 2.1 Modify `email_ingestion/lambda_handler.py` to raise exceptions instead of using `continue`
    - Replace `continue` after S3 download failure with `raise` to propagate the error
    - Add structured error logging (bucket name, object key, error type/message) before raising
    - Add exception handling for MCP endpoint failures (timeout, connection refused, HTTP 5xx) that logs and raises
    - Ensure unhandled exceptions propagate to trigger DLQ delivery after retries
    - _Requirements: 8.2, 8.3, 8.5_

- [x] 3. Checkpoint - Validate template and Lambda changes
  - Ensure all tests pass, ask the user if questions arise.
  - Run `aws cloudformation validate-template --template-body file://email_ingestion_stack.yaml` to verify template syntax
  - Verify no cross-stack references exist (no `Fn::ImportValue` in the template)

- [x] 4. Integrate with deployment and teardown scripts
  - [x] 4.1 Update `deploy_all.sh` with optional email ingestion step
    - Add Step 9 (after verification) gated by `ENABLE_EMAIL_INGESTION=true` environment variable
    - When enabled: package Lambda code (`zip -r`), deploy/update CloudFormation stack, wait for completion, run `aws lambda update-function-code` with the zip, display DNS instructions from stack outputs
    - When not enabled: print informational skip message (no error, no warning clutter)
    - _Requirements: 10.9, 11.8_

  - [x] 4.2 Update `teardown.sh` with optional email stack deletion
    - Add step between existing Step 4.5 and Step 5 to check if `contract-analyzer-email-ingestion` stack exists
    - If exists: delete the stack and wait for completion
    - If not exists: print informational skip message
    - No flag required — teardown always cleans up if the stack is present
    - _Requirements: 10.10_

- [ ]* 4.3 Validate stack independence (Property 1)
    - **Property 1: Stack Independence**
    - Grep template for `Fn::ImportValue`, `!ImportValue`, cross-stack references — verify none exist
    - Verify no resource types reference `api_and_email_stack`, `gateway_config`, `eks_cluster`, or `dynamodb_table` resources
    - **Validates: Requirements 10.3, 10.8, 11.2**

- [ ]* 4.4 Validate least-privilege IAM (Property 2)
    - **Property 2: Least-Privilege IAM Completeness**
    - Review IAM role in template — confirm exactly 4 permission scopes: s3:GetObject, ses:Send*, logs:*, sqs:SendMessage
    - Verify no AWS managed policies attached, no wildcards in resource ARNs
    - **Validates: Requirements 9.1, 9.2, 9.4, 9.6**

- [ ]* 4.5 Validate parameter constraint (Property 7)
    - **Property 7: Template Parameter Validation**
    - Verify `EmailDomain` parameter has `AllowedPattern: '.+\..+'` that rejects domains without a period
    - **Validates: Requirements 5.5, 10.7**

- [x] 5. Final checkpoint - Full validation
  - Ensure all tests pass, ask the user if questions arise.
  - Run `aws cloudformation validate-template --template-body file://email_ingestion_stack.yaml`
  - Verify `deploy_all.sh` runs without error when `ENABLE_EMAIL_INGESTION` is unset (skip path works)
  - Confirm `teardown.sh` handles missing email stack gracefully

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- The Lambda handler (`email_ingestion/lambda_handler.py`) already has full processing logic — only error handling changes are needed (raise instead of continue)
- The CloudFormation template uses `ZipFile` inline placeholder; the deploy script updates Lambda code after stack creation via `aws lambda update-function-code`
- No test framework is configured in this project — validation tasks use `aws cloudformation validate-template` and manual grep checks
- The SES Receipt Rule only defines an S3Action (no Lambda_Action) — Lambda is triggered via S3 event notification for cleaner retry semantics
- DeletionPolicy: Retain on SES Receipt Rule Set prevents accidental email routing disruption on stack deletion

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "2.1"] },
    { "id": 3, "tasks": ["4.1", "4.2"] },
    { "id": 4, "tasks": ["4.3", "4.4", "4.5"] }
  ]
}
```
