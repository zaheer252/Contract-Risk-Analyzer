# Bedrock AgentCore MCP Orchestrator

A production-grade integration of Amazon Bedrock AgentCore, Model Context Protocol (MCP), and enterprise workflow tools.

This repository provides a complete service architecture for deploying AI agents with managed tool orchestration, supporting local development, containerized EKS deployment, and secure gateway-based agent communication.

## Project Structure

```
├── mcp_server_project/          # MCP service (Python/FastMCP)
│   ├── mcp_server.py           # Core MCP service with business tools
│   ├── mcp_client.py           # Test client for local development
│   ├── requirements.txt        # Python dependencies
│   ├── Dockerfile              # Multi-stage amd64 build for EKS
│   ├── .dockerignore           # Docker build context exclusions
│   ├── build_amd64.sh          # Automated build & ECR push script
│   ├── k8s-deployment.yaml     # Complete Kubernetes manifests
│   └── EKS_DEPLOYMENT.md       # Deployment guide
├── api_gateway/                # REST API channel (Lambda + API GW)
│   ├── lambda_handler.py      # API Lambda — accepts doc uploads, calls MCP
│   └── requirements.txt       # Dependencies
├── email_ingestion/            # Email channel (SES → S3 → Lambda)
│   ├── lambda_handler.py      # Email Lambda — parses attachments, replies with report
│   └── requirements.txt       # Dependencies
├── web_ui/                     # Browser-based upload interface
│   ├── index.html             # Single-page app (drag-and-drop, risk display)
│   └── deploy.sh             # S3 static hosting deployment script
├── agent_hosting/              # Four Bedrock AgentCore examples
│   ├── 01-strands-with-bedrock-model/     # Strands agent (Bedrock)
│   ├── 02-langgraph-with-bedrock-model/   # LangGraph agent (Bedrock)
│   ├── 03-crewai-with-bedrock-model/      # CrewAI agents (Bedrock)
│   └── 04-strands-with-openai-model/      # Strands agent (OpenAI)
├── README.md                   # This file
├── gateway_config.yaml         # CloudFormation template for gateway
├── eks_cluster.yaml            # CloudFormation template for EKS cluster
├── dynamodb_table.yaml         # CloudFormation template for DynamoDB + export bucket
├── api_and_email_stack.yaml    # CloudFormation template for API + email pipeline
├── email_ingestion_stack.yaml  # CloudFormation template for SES email ingestion (OPTIONAL)
├── rest_api_stack.yaml         # CloudFormation template for REST API channel (OPTIONAL)
├── GATEWAY_SETUP.md            # Gateway deployment guide
├── EKS_SETUP_SUMMARY.md        # EKS infrastructure overview
└── QUICKSTART.sh               # Quick reference for deployment

```

## Overview

**MCP Server**: Exposes business workflow tools via FastMCP HTTP interface  
**Bedrock Agents**: Four example agents configured for production use  
**Gateway**: CloudFormation-managed connection between agents and MCP server  
**Deployment**: Three modes — local dev, EKS production, or gateway-only  

**AWS Configuration**:
- Region: `eu-north-1`
- Account: `715840489033`
- Model: `amazon.nova-pro-v1:0` (inference profile)
- Service: MCP server on port 8000

## Use Case

Contract risk analysis and business workflow automation powered by model-driven agents:

- **Contract Risk Detection**: Analyze contracts for risky clauses, missing protections, and financial exposure
- **Summarization**: Generate concise summaries from contracts and communications
- **Customer Service**: Format professional response messages and stakeholder notifications
- **Extensibility**: Add custom business tools as MCP resources

Agents invoke these tools through a managed Bedrock AgentCore Gateway, enabling secure, auditable automation workflows.

## Deployment Modes

### 1. Local Development (macOS / Linux)

Fastest way to test the MCP server and client locally:

```bash
# Start the MCP server
cd mcp_server_project
python mcp_server.py
# Output: MCP server listening on 0.0.0.0:8000

# In another terminal, run the test client
python mcp_client.py
```

**Use when**: Developing new tools, testing business logic, exploring MCP protocol  
**Duration**: ~30 seconds startup  
**Requirements**: Python 3.11+, AWS credentials (for future Bedrock integration)

### 2. EKS Production Deployment (Kubernetes)

Deploy the MCP server as a containerized service on Amazon EKS with auto-scaling:

```bash
# Build for amd64 (handles ARM→amd64 cross-compile on macOS)
cd mcp_server_project
./build_amd64.sh  # Pushes to ECR automatically

# Deploy to EKS cluster
kubectl apply -f k8s-deployment.yaml

# Verify
kubectl get pods -n bedrock-agentcore
kubectl logs -n bedrock-agentcore -l app=mcp-server -f
```

**Use when**: Running production workloads, requiring auto-scaling, needing high availability  
**Features**: 2-10 pod replicas, auto-scaling on CPU/memory, health checks, resource limits  
**Documentation**: See [mcp_server_project/EKS_DEPLOYMENT.md](mcp_server_project/EKS_DEPLOYMENT.md)

### 3. Gateway-Connected Agents (Bedrock AgentCore)

Connect agents to the MCP server through a managed CloudFormation gateway:

```bash
# Deploy the gateway (connects agents to MCP server)
aws cloudformation create-stack \
  --stack-name bedrock-agentcore-gateway-mcp \
  --template-body file://gateway_config.yaml \
  --region eu-north-1

# Agents now invoke MCP tools
# (Tool invocations flow: Agent → Gateway → MCP Server → Business Logic)
```

**Use when**: Agents need access to MCP tools, want managed infrastructure, need IAM authentication  
**Authentication**: IAM role-based, no API keys  
**Documentation**: See [GATEWAY_SETUP.md](GATEWAY_SETUP.md)

## Quick Start

### 1. Verify Prerequisites

```bash
python --version          # 3.11+
aws --version            # AWS CLI configured for eu-north-1
docker --version         # For EKS builds
kubectl version          # For EKS deployment
```

### 2. Run Locally (Fastest)

```bash
cd mcp_server_project
python mcp_server.py    # In terminal 1

python mcp_client.py    # In terminal 2
```

Expected output:
```
✓ summarize_text: "MASTER SERVICE AGREEMENT..."
✓ analyze_contract_risk: Risk Score 97/100 (critical)
✓ format_customer_response: "Hello Legal Team..."
```

### 3. Deploy to EKS (Production)

See [EKS_SETUP_SUMMARY.md](EKS_SETUP_SUMMARY.md) for complete workflow, or run:

```bash
./QUICKSTART.sh  # Shows all 5 deployment steps
```

## MCP Tools

The server exposes five production business tools:

| Tool | Input | Output | Purpose |
|------|-------|--------|---------|
| `parse_document` | content (base64/text), filename | JSON (extracted_text, format, char_count) | Parse PDF, DOCX, or TXT files into plain text |
| `summarize_text` | text (string) | summary (string) | Generate concise business summaries |
| `analyze_contract_risk` | contract_text, contract_type | JSON (risk_score, flagged_clauses, missing_protections) | Quick rule-based pattern matching (~50ms) |
| `deep_analyze_contract` | contract_text, contract_type | JSON (combined score, AI findings, negotiation priorities) | Hybrid: rules (40%) + Nova Pro AI (60%) (~3-5s) |
| `format_customer_response` | customer_name, subject, details | response (string) | Create professional customer/stakeholder messages |

All tools are stateless, idempotent, and support concurrent invocation.

## Data Storage (DynamoDB)

Every analysis result is automatically stored in DynamoDB for audit trail and analytics:

```bash
# Deploy the DynamoDB table
aws cloudformation create-stack \
  --stack-name contract-analyzer-dynamodb \
  --template-body file://dynamodb_table.yaml \
  --region eu-north-1
```

**Stored per analysis**: filename, contract_type, risk_score, risk_level, severity breakdown, timestamps, full findings JSON.

**Dashboard path**: DynamoDB → Export to S3 → Athena → QuickSight

**Indexes**: Query by date range (`by-date` GSI) or risk level (`by-risk-level` GSI).

Set `DYNAMODB_ENABLED=false` in the K8s ConfigMap to disable storage.

## Document Submission Channels

Three ways to submit contracts for analysis:

### Web UI (for legal teams)

A single-page drag-and-drop interface hosted on S3:

```bash
cd web_ui
./deploy.sh  # Uploads to S3, outputs the website URL
```

Features: drag-and-drop upload, contract type selection, color-coded risk display with scores, flagged clauses, and recommendations.

### REST API (for integrations)

Submit contracts programmatically via HTTP POST. Returns structured JSON with risk analysis.

```bash
# Submit a PDF contract
cat contract.pdf | base64 | jq -Rs '{filename: "contract.pdf", content: ., contract_type: "vendor"}' | \
  curl -X POST https://<api-id>.execute-api.eu-north-1.amazonaws.com/prod/analyze \
  -H "Content-Type: application/json" \
  -H "x-api-key: <your-api-key>" -d @-
```

> **Note**: The REST API is an **optional feature** deployed via a standalone CloudFormation stack (`rest_api_stack.yaml`). See [Optional: REST API](#optional-rest-api) for deployment instructions.

### Email (passive intake)

Forward contracts to `contracts@yourdomain.com`. The system:
1. Receives the email via SES
2. Extracts PDF/DOCX/TXT attachments
3. Analyzes each document
4. Replies to sender with a risk report

> **Note**: Email ingestion is an **optional feature** deployed via a standalone CloudFormation stack (`email_ingestion_stack.yaml`). The core platform operates fully without it. See [Optional: Email Ingestion](#optional-email-ingestion) for deployment instructions.

### Deploy Both Channels

```bash
aws cloudformation create-stack \
  --stack-name contract-analyzer-api-email \
  --template-body file://api_and_email_stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameters ParameterKey=EmailDomain,ParameterValue=yourdomain.com \
  --region eu-north-1
```

See stack outputs for the API endpoint URL and SES configuration instructions.

## Optional: Email Ingestion

The SES email ingestion pipeline is a **standalone, optional feature** that can be deployed independently without affecting the core platform. All other components (MCP server, API Gateway, web UI, EKS cluster) work flawlessly without it.

> **Prerequisite: Custom Domain Required.** This channel requires a domain you own (e.g., `yourcompany.com`) with DNS access to configure MX and TXT records. SES cannot receive email without domain verification. If you don't have a custom domain, use the **Web UI** or **REST API** channels instead — they work without any domain setup. Domains can be purchased for ~$3-12/year from Route 53, Namecheap, or any registrar.

### Deploy Email Ingestion

```bash
aws cloudformation create-stack \
  --stack-name contract-analyzer-email-ingestion \
  --template-body file://email_ingestion_stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameters \
    ParameterKey=EmailDomain,ParameterValue=cloudageglobal.com \
    ParameterKey=EmailRecipient,ParameterValue=contracts \
    ParameterKey=McpEndpoint,ParameterValue=http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp \
    ParameterKey=McpApiKey,ParameterValue=contract-analyzer-2024-secure-key \
  --region eu-north-1
```

### What It Provisions

- SES Receipt Rule Set (`contract-analyzer`) and Receipt Rule (`contract-intake`)
- Dedicated S3 bucket for incoming emails (encrypted, 30-day lifecycle)
- Lambda function for attachment extraction and MCP-based risk analysis
- SES domain identity and verification outputs
- Dead-letter queue for failed processing
- Dedicated IAM role (least-privilege)

### DNS Configuration

After deploying, configure your domain's DNS records (shown in stack outputs):

1. **MX Record**: `10 inbound-smtp.eu-north-1.amazonaws.com`
2. **TXT Record**: `_amazonses.yourdomain.com` → verification token from stack output

### Feature Isolation

- **Zero dependencies** on other stacks — deploys and deletes independently
- **No shared resources** — owns its own S3 bucket, IAM role, DLQ, and log group
- **Opt-in via deploy scripts** — set `ENABLE_EMAIL_INGESTION=true` with `deploy_all.sh`
- **Safe to remove** — deleting this stack has no impact on the core platform

### Remove Email Ingestion

```bash
aws cloudformation delete-stack \
  --stack-name contract-analyzer-email-ingestion \
  --region eu-north-1
```

The SES Receipt Rule Set is retained (DeletionPolicy: Retain) to prevent accidental email loss. Remove it manually if no longer needed.

## Optional: REST API

The REST API channel provides a programmatic HTTP endpoint (API Gateway + Lambda) for submitting contracts. It's a standalone stack that can be deployed independently.

### Deploy REST API

```bash
aws cloudformation create-stack \
  --stack-name contract-analyzer-rest-api \
  --template-body file://rest_api_stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameters \
    ParameterKey=McpEndpoint,ParameterValue=http://<mcp-lb-url>:8000/mcp \
    ParameterKey=McpApiKey,ParameterValue=contract-analyzer-2024-secure-key \
  --region eu-north-1

# Deploy Lambda code after stack creation
cd api_gateway && zip -r /tmp/api_lambda.zip . && cd ..
aws lambda update-function-code \
  --function-name contract-analyzer-api-prod \
  --zip-file fileb:///tmp/api_lambda.zip \
  --region eu-north-1
```

### What It Provisions

- API Gateway REST API with `/analyze` (POST) and `/health` (GET) endpoints
- API key authentication + usage plan (10 req/s, 1000/day quota)
- Lambda function for document processing via MCP
- Dead-letter queue for failed invocations
- Optional DynamoDB persistence (enabled by default)
- CORS support for browser-based access

### Usage

```bash
# Get your API key
aws apigateway get-api-keys --include-values --region eu-north-1

# Submit a contract
curl -X POST https://<api-id>.execute-api.eu-north-1.amazonaws.com/prod/analyze \
  -H "Content-Type: application/json" \
  -H "x-api-key: <your-api-key>" \
  -d '{"filename": "contract.pdf", "content": "<base64>", "contract_type": "vendor"}'

# Health check (no API key required)
curl https://<api-id>.execute-api.eu-north-1.amazonaws.com/prod/health
```

### Feature Toggle

Set `ENABLE_REST_API=true` with `deploy_all.sh` to deploy automatically.

## Architecture

```
┌─────────────────────────────────────────┐
│         Bedrock Agents                  │
│  (Strands, LangGraph, CrewAI, etc.)     │
└────────────────┬────────────────────────┘
                 │
                 │ Tool Requests
                 ▼
┌─────────────────────────────────────────┐
│  Bedrock AgentCore Gateway (CloudFormation)
│  - IAM role-based authentication        │
│  - CloudWatch logging                   │
│  - Managed infrastructure                │
└────────────────┬────────────────────────┘
                 │
                 │ HTTP POST /mcp
                 ▼
┌─────────────────────────────────────────┐
│    MCP Server (Python/FastMCP)          │
│    - summarize_text                     │
│    - analyze_contract_risk              │
│    - format_customer_response           │
│    - Stateless HTTP interface           │
└─────────────────────────────────────────┘
```

**Deployment Options**:
- **Local**: Direct HTTP (localhost:8000)
- **EKS**: Kubernetes service (bedrock-agentcore namespace)
- **Gateway**: CloudFormation-managed endpoint

## Gateway Configuration

## Gateway Configuration

A Bedrock AgentCore Gateway (CloudFormation-managed) connects agents to the MCP server:

**Features**:
- Target: MCP server endpoint (`http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp`)
- Authentication: IAM role-based (no API keys)
- Logging: CloudWatch logs at `/aws/bedrock-agentcore/gateway/mcp-server`
- Update: Stack updates via `aws cloudformation update-stack`

**Deploy**:
```bash
aws cloudformation create-stack \
  --stack-name bedrock-agentcore-gateway-mcp \
  --template-body file://gateway_config.yaml \
  --region eu-north-1
```

See [GATEWAY_SETUP.md](GATEWAY_SETUP.md) for configuration, testing, and troubleshooting.

## Deploy to EKS

Production-grade deployment on Amazon EKS with amd64 architecture targeting:

**Build & Deploy** (one command each):
```bash
cd mcp_server_project
./build_amd64.sh                     # Builds for amd64, pushes to ECR
kubectl apply -f k8s-deployment.yaml # Deploys to EKS
```

**Features**:
- Multi-stage Docker build (optimized ~150MB image)
- Cross-platform build on macOS (ARM→amd64 via docker buildx)
- 2-10 pod replicas with auto-scaling
- Liveness & readiness probes
- Security hardened (non-root user, read-only filesystem, no capabilities)
- Resource limits: 500m CPU / 512Mi memory per pod

**Verify Deployment**:
```bash
kubectl get pods -n bedrock-agentcore
kubectl logs -n bedrock-agentcore -l app=mcp-server -f
kubectl port-forward -n bedrock-agentcore svc/mcp-server 8000:8000
```

See [mcp_server_project/EKS_DEPLOYMENT.md](mcp_server_project/EKS_DEPLOYMENT.md) and [EKS_SETUP_SUMMARY.md](EKS_SETUP_SUMMARY.md) for detailed guidance.

## Run Locally (Development)

1. Configure AWS credentials for `eu-north-1`:
   ```bash
   aws configure
   ```

2. Start the MCP server:
   ```bash
   cd mcp_server_project
   python mcp_server.py
   ```

3. In another terminal, run the test client:
   ```bash
   cd mcp_server_project
   python mcp_client.py
   ```

Expected output:
```
Testing MCP tools...
✓ Tool: summarize_text
✓ Tool: analyze_contract_risk (Risk Score: 97/100)
✓ Tool: format_customer_response
All contract analysis tools working correctly!
```

## Authentication

The MCP server uses **Amazon Cognito** for JWT-based authentication when accessed through the Bedrock AgentCore Gateway:

- **User Pool**: `MCPServerPool` (eu-north-1)
- **Discovery URL**: Configured in `.bedrock_agentcore.yaml` as `customJWTAuthorizer`
- **Credentials Storage**: AWS Secrets Manager (`mcp_server/cognito/credentials`)
- **Internal traffic**: Cluster-internal K8s communication (Lambda → MCP) bypasses Cognito auth

Setup is handled automatically by `ConfigureLaunchAgentCoreRuntime.py`. Cleanup via `cleanup.py`.

## Documentation

| Document | Purpose |
|----------|---------|
| [GATEWAY_SETUP.md](GATEWAY_SETUP.md) | Deploy and test Bedrock AgentCore Gateway |
| [mcp_server_project/EKS_DEPLOYMENT.md](mcp_server_project/EKS_DEPLOYMENT.md) | Build and deploy MCP server to EKS |
| [EKS_SETUP_SUMMARY.md](EKS_SETUP_SUMMARY.md) | Architecture decisions and infrastructure overview |
| [QUICKSTART.sh](QUICKSTART.sh) | 5-step deployment reference |

## Production Checklist

Before deploying to production:

- [ ] AWS credentials configured for eu-north-1
- [ ] EKS cluster accessible (for Kubernetes deployment)
- [ ] docker buildx available (for cross-platform builds)
- [ ] mcp_server.py tested locally with mcp_client.py
- [ ] requirements.txt pinned to specific versions
- [ ] gateway_config.yaml reviewed and customized
- [ ] CloudFormation stack deployment planned
- [ ] CloudWatch logging configured
- [ ] Resource limits validated for your workload
- [ ] Rollback procedures documented
- [ ] (Optional) Email ingestion: domain verified, MX/TXT records configured
- [ ] (Optional) REST API: API key secured, rate limits appropriate

## Production Guidance

**Customization**:
- Update `eu-north-1` region if deploying to a different region
- Modify resource requests/limits in k8s-deployment.yaml for your workload
- Add custom business tools to mcp_server.py as needed

**Security**:
- Use AWS Secrets Manager for sensitive configuration (Cognito credentials stored at `mcp_server/cognito/credentials`)
- Amazon Cognito for JWT-based authentication on AgentCore runtime
- Enable VPC endpoints for private communication
- Configure network policies in EKS cluster
- Audit IAM role permissions regularly
- Enable X-Ray tracing for end-to-end observability

**Monitoring**:
- CloudWatch Logs: `/aws/bedrock-agentcore/gateway/mcp-server`
- Prometheus metrics on pod port 8000 (configured in deployment)
- Pod auto-scaling based on CPU/memory metrics
- Configure alarms for pod crashes or deployment failures

**High Availability**:
- Minimum 2 pod replicas (configured in k8s-deployment.yaml)
- Pod anti-affinity spreads replicas across nodes
- HPA scales to 10 replicas under load
- Consider multi-AZ EKS cluster for zone redundancy

## Architecture

This project connects three layers:

1. **Agent Layer**: Bedrock agents (Strands, LangGraph, CrewAI) + 4 agent examples
2. **Gateway Layer**: Managed CloudFormation stack (IAM, logging, MCP endpoint routing)
3. **Tool Layer**: MCP service (HTTP FastMCP, Python-based business tools)

Each layer can be deployed independently or together.

## Environment

- **AWS Account**: 715840489033
- **Region**: eu-north-1  
- **Model**: amazon.nova-pro-v1:0 (inference profile)
- **Language**: Python 3.11
- **MCP Framework**: FastMCP (HTTP-based, stateless)
- **Container Registry**: ECR (legal-doc-analyzer)
- **Kubernetes**: Amazon EKS (bedrock-agentcore namespace)
- **Email Domain**: cloudageglobal.com
- **Email Address**: contracts@cloudageglobal.com
- **Web UI**: http://contract-analyzer-ui-715840489033.s3-website.eu-north-1.amazonaws.com
- **MCP Endpoint**: http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp
- **SES Status**: Sandbox mode (recipients must be verified before receiving replies)

## Support

For deployment issues:
1. Check [EKS_DEPLOYMENT.md](mcp_server_project/EKS_DEPLOYMENT.md) troubleshooting section
2. Review CloudWatch logs: `kubectl logs -n bedrock-agentcore -l app=mcp-server`
3. Verify pod events: `kubectl describe pod -n bedrock-agentcore <pod-name>`
4. Test locally first: `python mcp_client.py`
