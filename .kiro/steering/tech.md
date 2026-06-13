# Tech Stack

## Language & Runtime

- Python 3.11
- No test framework configured

## Core Libraries

| Library | Purpose |
|---------|---------|
| `mcp>=1.10.0` (FastMCP) | MCP server framework, stateless HTTP transport |
| `bedrock-agentcore<=0.1.5` | Bedrock AgentCore runtime SDK |
| `bedrock-agentcore-starter-toolkit==0.1.14` | AgentCore deployment toolkit |
| `strands-agents`, `strands-agents-tools` | Strands agent framework |
| `langgraph`, `langchain[aws]`, `langchain-community` | LangGraph agent framework |
| `crewai` | CrewAI multi-agent framework |
| `boto3` | AWS SDK |

## Infrastructure

- **Container**: Docker (multi-stage build, `python:3.11-slim-bookworm`, amd64 target)
- **Orchestration**: Amazon EKS (Kubernetes)
- **Registry**: Amazon ECR (`legal-doc-analyzer`)
- **IaC**: CloudFormation (gateway), Kubernetes YAML manifests
- **Build**: Docker buildx for cross-platform ARM→amd64

## Common Commands

### Local Development

```bash
cd mcp_server_project
python mcp_server.py       # Start MCP server on port 8000
python mcp_client.py       # Run test client
```

### Email Ingestion (Optional)

```bash
# Deploy standalone email stack
ENABLE_EMAIL_INGESTION=true ./deploy_all.sh

# Or deploy manually
aws cloudformation create-stack \
  --stack-name contract-analyzer-email-ingestion \
  --template-body file://email_ingestion_stack.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameters \
    ParameterKey=EmailDomain,ParameterValue=cloudageglobal.com \
    ParameterKey=EmailRecipient,ParameterValue=contracts \
    ParameterKey=ReplyFromAddress,ParameterValue=contracts@cloudageglobal.com \
    ParameterKey=CreateSESIdentity,ParameterValue=false \
  --region eu-north-1

# Update Lambda code after stack creation
cd email_ingestion && zip -r /tmp/email_lambda.zip . && cd ..
aws lambda update-function-code \
  --function-name contract-analyzer-email-prod \
  --zip-file fileb:///tmp/email_lambda.zip \
  --region eu-north-1
```

### Build & Deploy to EKS

```bash
cd mcp_server_project
./build_amd64.sh                      # Build amd64 image, push to ECR
kubectl apply -f k8s-deployment.yaml  # Deploy to EKS cluster
kubectl get pods -n bedrock-agentcore # Verify pods running
```

### Gateway Deployment

```bash
aws cloudformation create-stack \
  --stack-name bedrock-agentcore-gateway-mcp \
  --template-body file://gateway_config.yaml \
  --region eu-north-1
```

### Monitoring & Debugging

```bash
kubectl logs -n bedrock-agentcore -l app=mcp-server -f
kubectl port-forward -n bedrock-agentcore svc/mcp-server 8000:8000
kubectl describe pod -n bedrock-agentcore <pod-name>
```

## Dependency Management

- Each component has its own `requirements.txt`
- Pin versions for reproducibility in production
- No shared virtual environment; each agent example is self-contained
