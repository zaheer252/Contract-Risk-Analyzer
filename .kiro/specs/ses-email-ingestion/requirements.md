# Requirements Document

## Introduction

This feature configures Amazon SES Receipt Rules in the eu-north-1 region to intercept incoming emails addressed to a specific domain, store raw emails in S3, and trigger a Lambda pipeline for contract document analysis via Bedrock Agents. The feature is an **optional, independently deployable** component of the Contract Risk Analyzer platform — packaged as a standalone CloudFormation template (`email_ingestion_stack.yaml`) that can be deployed or removed without affecting the core platform (MCP server, API Gateway, EKS cluster, web UI). The template codifies the SES receipt rule configuration as infrastructure-as-code, including domain verification, MX record guidance, S3 event notification wiring, and error handling for the full ingestion flow. Other project components operate flawlessly whether or not this stack is deployed.

## Glossary

- **SES_Receipt_Rule_Set**: An Amazon SES resource that groups one or more receipt rules controlling how incoming email is handled
- **SES_Receipt_Rule**: A rule within a rule set that matches recipient addresses and defines ordered actions (S3 store, Lambda invoke, SNS notify)
- **Email_Bucket**: The S3 bucket (`contract-analyzer-emails-715840489033-eu-north-1`) that stores raw incoming email objects deposited by SES
- **Email_Lambda**: The Lambda function (`contract-analyzer-email-prod`) that parses email attachments and invokes MCP tools for contract risk analysis
- **MX_Record**: A DNS record that directs email for a domain to the SES inbound SMTP endpoint (`inbound-smtp.eu-north-1.amazonaws.com`)
- **Domain_Verification**: The process of proving ownership of a domain in SES via a TXT DNS record
- **S3_Action**: An SES receipt rule action that stores the raw email MIME object in a specified S3 bucket and key prefix
- **Lambda_Action**: An SES receipt rule action that invokes a Lambda function with the email metadata
- **Recipient_Condition**: The email address or domain pattern that a receipt rule matches against
- **Email_Ingestion_Stack**: The standalone, optional CloudFormation template (`email_ingestion_stack.yaml`) that provisions all email ingestion resources independently from the core platform
- **Core_Platform**: The existing project infrastructure (MCP server on EKS, API Gateway Lambda, web UI, DynamoDB) that operates independently of the email ingestion feature
- **Bedrock_Agent**: The AI agent that performs contract risk analysis using Nova Pro model via MCP tools
- **SNS_Topic**: An Amazon SNS topic used for bounce/complaint notifications and dead-letter delivery

## Requirements

### Requirement 1: SES Receipt Rule Set Provisioning

**User Story:** As a platform operator, I want the SES receipt rule set provisioned via CloudFormation, so that the email ingestion infrastructure is reproducible and version-controlled.

#### Acceptance Criteria

1. WHEN the CloudFormation stack is deployed, THE Email_Ingestion_Stack SHALL create an SES_Receipt_Rule_Set named `contract-analyzer` in the eu-north-1 region
2. WHEN the SES_Receipt_Rule_Set is created, THE Email_Ingestion_Stack SHALL activate the rule set as the account-level active receipt rule set, replacing any previously active rule set
3. IF an SES_Receipt_Rule_Set named `contract-analyzer` already exists in the account, THEN THE Email_Ingestion_Stack SHALL complete deployment without failure by importing or referencing the existing rule set rather than attempting to create a duplicate
4. WHEN the CloudFormation stack is deleted or updated, THE Email_Ingestion_Stack SHALL retain the SES_Receipt_Rule_Set (DeletionPolicy: Retain) to prevent accidental email service disruption
5. IF the SES_Receipt_Rule_Set activation fails due to an AWS service error, THEN THE Email_Ingestion_Stack SHALL roll back the stack and report the failure in the stack events with an error message indicating the activation failure reason

### Requirement 2: SES Receipt Rule Configuration

**User Story:** As a platform operator, I want a receipt rule that matches incoming emails to the contract intake address, so that only relevant emails enter the analysis pipeline.

#### Acceptance Criteria

1. THE SES_Receipt_Rule SHALL be named `contract-intake` and belong to the `contract-analyzer` SES_Receipt_Rule_Set
2. THE SES_Receipt_Rule SHALL match emails addressed to the Recipient_Condition defined by the `EmailRecipient` and `EmailDomain` CloudFormation parameters (format: `<recipient>@<domain>`)
3. THE SES_Receipt_Rule SHALL be enabled upon creation
4. WHEN a matching email is received, THE SES_Receipt_Rule SHALL execute an S3_Action that stores the raw MIME email in the Email_Bucket with the key prefix `incoming/`
5. WHEN a matching email is received, THE SES_Receipt_Rule SHALL execute the actions in the following order: S3_Action first, then a Lambda_Action that invokes the Email_Lambda function
6. THE SES_Receipt_Rule SHALL apply TLS encryption policy requiring inbound connections to use STARTTLS, and IF a sending mail server does not support TLS, THEN THE SES_Receipt_Rule SHALL bounce the email
7. THE `contract-analyzer` SES_Receipt_Rule_Set SHALL be set as the active receipt rule set so that the SES_Receipt_Rule processes incoming emails

### Requirement 3: S3 Storage of Raw Emails

**User Story:** As a platform operator, I want incoming emails stored in S3 before processing, so that there is a durable record of all received emails regardless of processing outcome.

#### Acceptance Criteria

1. WHEN SES executes the S3_Action, THE SES_Receipt_Rule SHALL store the raw email object in the Email_Bucket under the key prefix `incoming/` using the SES message ID as the object key suffix to ensure uniqueness
2. THE Email_Bucket SHALL have a bucket policy granting `s3:PutObject` permission to the SES service principal for the `incoming/` prefix
3. THE Email_Bucket SHALL enforce server-side encryption (AES-256) on all stored email objects
4. WHILE emails are stored in the Email_Bucket, THE Email_Bucket SHALL apply a lifecycle rule that deletes objects older than 30 days
5. THE Email_Bucket SHALL block all public access via the S3 public access block configuration

### Requirement 4: Lambda Trigger from S3 Event

**User Story:** As a platform operator, I want the email processing Lambda triggered automatically when a new email lands in S3, so that contract analysis happens without manual intervention.

#### Acceptance Criteria

1. WHEN a new object is created in the Email_Bucket under the `incoming/` prefix with event type `s3:ObjectCreated:*`, THE Email_Bucket SHALL send an S3 event notification to the Email_Lambda function
2. THE Email_Lambda SHALL have a resource-based policy allowing invocation from the S3 service principal (`s3.amazonaws.com`) scoped to the Email_Bucket ARN and restricted to the owning AWS account via a SourceAccount condition
3. WHEN the S3 event notification is configured, THE Email_Ingestion_Stack SHALL declare the Email_Lambda function and its resource-based permission before the Email_Bucket notification configuration by establishing an explicit dependency ordering between these resources
4. IF the Email_Lambda invocation fails or is throttled, THEN THE S3 event notification SHALL retry delivery according to S3 standard retry behavior
5. WHEN the Email_Ingestion_Stack is deployed, THE Email_Bucket notification configuration SHALL specify the `incoming/` prefix filter and no suffix filter, ensuring only objects under that prefix path trigger the Email_Lambda

### Requirement 5: Domain Verification and DNS Configuration

**User Story:** As a platform operator, I want clear guidance and validation for domain DNS setup, so that SES can receive emails for the configured domain.

#### Acceptance Criteria

1. THE Email_Ingestion_Stack SHALL output the required MX record value in the format `10 inbound-smtp.<region>.amazonaws.com` where `<region>` is the stack's deployed AWS region, as a stack output named with a key containing "MX"
2. THE Email_Ingestion_Stack SHALL output the SES domain verification TXT record name (in the format `_amazonses.<EmailDomain>`) and its corresponding verification token value as separate stack outputs
3. THE Email_Ingestion_Stack SHALL create an `AWS::SES::EmailIdentity` resource using the value of the `EmailDomain` parameter as the domain identity
4. THE Email_Ingestion_Stack SHALL output DNS configuration instructions as a single stack output value that includes at minimum: the MX record to add, the TXT verification record to add, and the SES receipt rule creation command referencing the configured EmailRecipient and EmailDomain parameters
5. IF the `EmailDomain` parameter value is empty, THEN THE Email_Ingestion_Stack SHALL fail validation with an error indicating that a non-empty domain is required

### Requirement 6: Email Processing and Attachment Extraction

**User Story:** As a contract analyst, I want incoming email attachments automatically extracted and analyzed, so that contract risks are identified without manual document handling.

#### Acceptance Criteria

1. WHEN the Email_Lambda is triggered, THE Email_Lambda SHALL download the raw email object from the Email_Bucket using the S3 key from the event payload
2. WHEN the raw email is downloaded, THE Email_Lambda SHALL parse the MIME message and extract all attachments with extensions: pdf, docx, doc, txt, text, md
3. IF no supported attachments are found in an email, THEN THE Email_Lambda SHALL send a reply to the sender indicating that no analyzable documents were detected
4. WHEN supported attachments are extracted, THE Email_Lambda SHALL invoke the MCP `parse_document` tool for each attachment with the file content and filename
5. WHEN document text is extracted, THE Email_Lambda SHALL invoke the MCP `analyze_contract_risk` tool with the extracted text and contract type `general`

### Requirement 7: Analysis Result Delivery via Email Reply

**User Story:** As a contract submitter, I want to receive a risk analysis report via email reply, so that I get actionable results in the same channel I submitted the contract.

#### Acceptance Criteria

1. WHEN all attachments in an email have been analyzed, THE Email_Lambda SHALL compose a risk report containing: risk score, risk level, flagged clauses, missing protections, and summary for each document
2. WHEN the risk report is composed, THE Email_Lambda SHALL send the report as a reply to the original sender via SES using the configured `ReplyFromAddress`
3. THE Email_Lambda SHALL format the reply subject as `Re: <original_subject> - Risk Analysis Complete`
4. THE Email_Lambda IAM role SHALL have `ses:SendEmail` and `ses:SendRawEmail` permissions to send reply emails
5. IF an individual attachment analysis fails, THEN THE Email_Lambda SHALL include the error message for that attachment in the risk report and continue processing remaining attachments

### Requirement 8: Error Handling and Dead Letter Configuration

**User Story:** As a platform operator, I want failed email processing attempts captured and surfaced, so that no contract submissions are silently lost.

#### Acceptance Criteria

1. THE Email_Lambda SHALL be configured with a dead-letter queue (SNS_Topic or SQS queue) to capture invocation failures after the maximum retry count of 2 asynchronous invocation attempts is exhausted
2. IF the Email_Lambda fails to download the email from S3, THEN THE Email_Lambda SHALL log a structured error entry to CloudWatch containing the S3 bucket name, object key, and the error type and message, and SHALL raise an exception to signal invocation failure to the Lambda service
3. IF the MCP endpoint does not respond within 60 seconds or returns a connection error (TCP connection refused, DNS resolution failure, or HTTP 5xx response), THEN THE Email_Lambda SHALL log the connection error and the email S3 key, and SHALL raise an exception to signal invocation failure to the Lambda service
4. THE Email_Lambda CloudWatch log group SHALL retain logs for 14 days
5. WHEN the Email_Lambda raises an unhandled exception or returns an error response during processing of an S3 event record, THE Email_Lambda SHALL propagate the failure so the Lambda service records the invocation as failed, enabling dead-letter queue delivery and CloudWatch error metric increments

### Requirement 9: IAM Permissions and Security

**User Story:** As a security engineer, I want the email pipeline to follow least-privilege IAM, so that compromised components have minimal blast radius.

#### Acceptance Criteria

1. THE Email_Lambda IAM role SHALL have `s3:GetObject` permission scoped to the Email_Bucket ARN with the `incoming/*` key prefix only
2. THE Email_Lambda IAM role SHALL have `ses:SendEmail` and `ses:SendRawEmail` permissions scoped to the verified domain identity ARN in the deployment region
3. THE Email_Bucket policy SHALL grant `s3:PutObject` permission only to the SES service principal (`ses.amazonaws.com`), conditioned on the AWS account ID via `aws:Referer` or `aws:SourceAccount`
4. THE Email_Lambda IAM role SHALL NOT have any permissions beyond `s3:GetObject` on the Email_Bucket `incoming/*` prefix, `ses:SendEmail` and `ses:SendRawEmail` on the verified domain identity, CloudWatch Logs actions (`logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`) scoped to the function's log group, and `sqs:SendMessage` scoped to the designated dead-letter queue ARN
5. IF an inbound email connection does not support TLS, THEN THE SES_Receipt_Rule SHALL reject the email and not deposit it into the Email_Bucket
6. THE Email_Lambda IAM role SHALL have `sqs:SendMessage` permission scoped to a single designated dead-letter queue ARN for failed processing records
7. THE Email_Bucket policy SHALL deny all requests that are not made over HTTPS by including a deny statement conditioned on `aws:SecureTransport` equals `false`

### Requirement 10: Standalone CloudFormation Template and Parameterization

**User Story:** As a platform operator, I want the SES email ingestion infrastructure defined in a standalone CloudFormation template separate from the core platform, so that email ingestion is an optional feature that can be deployed or removed independently without impacting other project components.

#### Acceptance Criteria

1. THE Email_Ingestion_Stack SHALL be defined in a standalone template file named `email_ingestion_stack.yaml` at the project root, separate from `api_and_email_stack.yaml` and all other existing CloudFormation templates
2. THE Email_Ingestion_Stack SHALL accept `EmailDomain` (default: `example.com`), `EmailRecipient` (default: `contracts`), and `McpEndpoint` (default: `http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp`) as parameters of type String
3. THE Email_Ingestion_Stack SHALL provision all email ingestion resources self-contained within the template, including the Email_Bucket, Email_Lambda, SES_Receipt_Rule_Set, SES_Receipt_Rule, SES Email Identity, IAM role, dead-letter queue, and CloudWatch log group, without referencing or importing outputs from any other CloudFormation stack
4. THE Email_Ingestion_Stack SHALL export the SES receipt rule set name with export name `${AWS::StackName}-ReceiptRuleSetName` and the receipt rule name with export name `${AWS::StackName}-ReceiptRuleName` as stack outputs
5. WHEN the stack is updated with a new `EmailDomain` value, THE Email_Ingestion_Stack SHALL update the SES domain identity resource and the receipt rule recipient condition to use the new `${EmailRecipient}@${EmailDomain}` address
6. THE Email_Ingestion_Stack SHALL use `DeletionPolicy: Retain` and `UpdateReplacePolicy: Retain` on the SES_Receipt_Rule_Set resource to prevent accidental deletion of active email routing
7. IF the `EmailDomain` parameter value does not contain at least one period character, THEN THE Email_Ingestion_Stack SHALL fail validation with an `AllowedPattern` constraint error before deployment begins
8. THE Email_Ingestion_Stack SHALL NOT declare any resources that modify, depend on, or reference the existing `api_and_email_stack.yaml`, `gateway_config.yaml`, `eks_cluster.yaml`, or `dynamodb_table.yaml` templates
9. THE `deploy_all.sh` script SHALL treat the Email_Ingestion_Stack as optional by deploying it only when an `ENABLE_EMAIL_INGESTION` environment variable or flag is set, and SHALL skip deployment without error when the flag is absent
10. THE `teardown.sh` script SHALL treat the Email_Ingestion_Stack as optional by deleting it only when the stack exists in the account, and SHALL skip deletion without error when the stack is not present

### Requirement 11: Feature Isolation and Optional Deployment

**User Story:** As a platform operator, I want the email ingestion feature to be fully isolated from other project components, so that the core platform (MCP server, API Gateway, web UI, EKS cluster) operates flawlessly whether or not the email ingestion stack is deployed.

#### Acceptance Criteria

1. THE Core_Platform (MCP server, API Gateway Lambda, web UI, EKS cluster, DynamoDB table) SHALL deploy, operate, and serve requests successfully without the Email_Ingestion_Stack being deployed
2. THE Email_Ingestion_Stack SHALL NOT create, modify, or depend on any resources defined in the `api_and_email_stack.yaml`, `gateway_config.yaml`, `eks_cluster.yaml`, or `dynamodb_table.yaml` templates
3. THE Email_Lambda SHALL connect to the MCP server using the `McpEndpoint` parameter value passed at stack deployment time, and SHALL NOT require the MCP server to have any configuration or awareness of the email ingestion feature
4. THE Email_Ingestion_Stack SHALL create its own dedicated IAM role, S3 bucket, SQS dead-letter queue, and CloudWatch log group without sharing these resources with any other stack
5. IF the Email_Ingestion_Stack is deleted, THEN THE Core_Platform SHALL continue operating without errors, degradation, or configuration changes
6. IF the Email_Ingestion_Stack is deployed after the Core_Platform, THEN THE Email_Ingestion_Stack SHALL not require any updates or redeployments to the Core_Platform stacks
7. THE Email_Lambda source code and dependencies SHALL reside in the `email_ingestion/` directory and SHALL NOT import modules from or share runtime dependencies with the `api_gateway/`, `mcp_server_project/`, or `web_ui/` directories
8. WHEN the `deploy_all.sh` script is executed without the email ingestion flag enabled, THE script SHALL deploy all Core_Platform components successfully and SHALL NOT produce any warnings or errors about missing email ingestion configuration
