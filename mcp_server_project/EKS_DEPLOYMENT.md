# MCP Server EKS Deployment Guide

This guide explains how to build the MCP server for amd64 architecture on macOS and deploy it to Amazon EKS.

## Prerequisites

- macOS with Docker Desktop installed
- AWS CLI configured with credentials for eu-north-1
- kubectl configured to access your EKS cluster
- jq (for JSON parsing in build script)

## Architecture

- **Base Image**: Python 3.11 slim (Debian Bookworm)
- **Target Architecture**: linux/amd64 (Intel/AMD processors)
- **Build Strategy**: Multi-stage build for optimized image size
- **Non-root User**: bedrock_agentcore (UID 1000)

## Build Process

The `build_amd64.sh` script handles the entire build pipeline:

1. Verifies Docker buildx is available (required for cross-platform builds on macOS)
2. Creates ECR repository if needed
3. Authenticates with AWS ECR
4. Builds image for amd64 architecture
5. Pushes image to ECR

### Step 1: Build and Push Image

```bash
cd mcp_server_project
chmod +x build_amd64.sh
./build_amd64.sh
```

This script will:
- Use `docker buildx` to cross-compile from macOS ARM to Linux amd64
- Push the built image directly to ECR
- Output the image URI and details

Expected output:
```
Image built and pushed successfully!
Image available at: 715840489033.dkr.ecr.eu-north-1.amazonaws.com/legal-doc-analyzer:latest
```

## Deploy to EKS

### Step 2: Deploy to Cluster

```bash
kubectl apply -f k8s-deployment.yaml
```

This creates:
- **Namespace**: `bedrock-agentcore` - isolated namespace for Bedrock resources
- **ConfigMap**: Environment variables (AWS_REGION, LOG_LEVEL)
- **ServiceAccount**: IAM-enabled service account for pod authentication
- **Deployment**: 2 replicas with RollingUpdate strategy
- **Service**: ClusterIP exposing port 8000
- **HPA**: Auto-scaling from 2 to 10 replicas based on CPU/memory

### Step 3: Verify Deployment

```bash
# Check deployment status
kubectl get deployment -n bedrock-agentcore
kubectl get pods -n bedrock-agentcore

# View pod logs
kubectl logs -n bedrock-agentcore -l app=mcp-server -f

# Port-forward to test locally
kubectl port-forward -n bedrock-agentcore svc/mcp-server 8000:8000
```

### Step 4: Test the Service

From a local terminal:

```bash
# List available tools
curl http://localhost:8000/mcp

# Test a tool invocation
curl -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -d '{"method": "tools/call", "params": {"name": "analyze_contract_risk", "arguments": {"contract_text": "This agreement shall automatically renew.", "contract_type": "vendor"}}}'
```

## Container Configuration

### Security Settings

The container is hardened with:
- **Non-root user**: bedrock_agentcore (UID 1000)
- **Read-only root filesystem**: tmpfs mounted for temp files
- **No privilege escalation**: allowPrivilegeEscalation: false
- **Dropped capabilities**: all Linux capabilities dropped

### Resource Limits

- **Request**: 100m CPU, 256Mi memory
- **Limit**: 500m CPU, 512Mi memory

Adjust in `k8s-deployment.yaml` if needed for your workload.

### Health Checks

- **Liveness probe**: Checks /mcp endpoint every 30s (fail after 3 attempts)
- **Readiness probe**: Checks /mcp endpoint every 10s (fail after 2 attempts)

## Troubleshooting

### Build Fails: "No space left on device"

Docker buildx cache may be full. Clean up:
```bash
docker buildx du
docker buildx prune
```

### Image Not Found in ECR

Verify the image was pushed:
```bash
aws ecr describe-images \
  --repository-name legal-doc-analyzer \
  --region eu-north-1
```

### Pod Stuck in CrashLoopBackOff

Check logs:
```bash
kubectl logs -n bedrock-agentcore <pod-name>
kubectl describe pod -n bedrock-agentcore <pod-name>
```

Verify requirements.txt is correct and all dependencies are installed.

### Gateway Cannot Reach MCP Server

Update the gateway endpoint to the Kubernetes service:
```
http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp
```

In `gateway_config.yaml`, update the `MCPEndpoint` parameter before deploying the CloudFormation stack.

## Updating the Deployment

To deploy a new version:

1. Make code changes
2. Run `./build_amd64.sh` again (creates new image with `latest` tag)
3. Redeploy to EKS:
   ```bash
   kubectl rollout restart deployment/mcp-server -n bedrock-agentcore
   ```

Or for a different image tag:
```bash
docker buildx build --platform linux/amd64 --tag <account>.dkr.ecr.eu-north-1.amazonaws.com/legal-doc-analyzer:v2.0 --push .
kubectl set image deployment/mcp-server -n bedrock-agentcore mcp-server=<account>.dkr.ecr.eu-north-1.amazonaws.com/legal-doc-analyzer:v2.0
```

## Next Steps

1. Update `gateway_config.yaml` to reference the EKS service endpoint
2. Redeploy the Bedrock AgentCore gateway
3. Test agent-to-MCP tool invocations through Bedrock AgentCore
