#!/usr/bin/env zsh
# Quick reference: Deploy Contract Risk Analyzer
# For full automated deployment, run: ./deploy_all.sh

GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}Contract Risk Analyzer — Deployment Quickstart${NC}\n"

# Full auto
echo -e "${GREEN}Option A: One-command deployment${NC}"
echo "   ./deploy_all.sh"
echo ""

# Manual steps
echo -e "${GREEN}Option B: Step by step${NC}"
echo ""

echo -e "${GREEN}1. Create EKS cluster (if needed, ~15 min)${NC}"
echo "   aws cloudformation create-stack \\"
echo "     --stack-name bedrock-agentcore-eks \\"
echo "     --template-body file://eks_cluster.yaml \\"
echo "     --capabilities CAPABILITY_NAMED_IAM \\"
echo "     --region eu-north-1"
echo ""

echo -e "${GREEN}2. Build and push Docker image${NC}"
echo "   cd mcp_server_project"
echo "   ./build_amd64.sh"
echo ""

echo -e "${GREEN}3. Deploy to EKS${NC}"
echo "   aws eks update-kubeconfig --name bedrock-agentcore-cluster --region eu-north-1"
echo "   kubectl apply -f k8s-deployment.yaml"
echo ""

echo -e "${GREEN}4. Deploy gateway${NC}"
echo "   aws cloudformation create-stack \\"
echo "     --stack-name bedrock-agentcore-gateway-mcp \\"
echo "     --template-body file://gateway_config.yaml \\"
echo "     --capabilities CAPABILITY_NAMED_IAM \\"
echo "     --region eu-north-1"
echo ""

echo -e "${GREEN}5. Deploy Web UI${NC}"
echo "   cd web_ui && ./deploy.sh"
echo ""

echo -e "${GREEN}6. (Optional) Deploy Email Ingestion${NC}"
echo "   ENABLE_EMAIL_INGESTION=true ./deploy_all.sh"
echo "   # Or manually:"
echo "   aws cloudformation create-stack \\"
echo "     --stack-name contract-analyzer-email-ingestion \\"
echo "     --template-body file://email_ingestion_stack.yaml \\"
echo "     --capabilities CAPABILITY_NAMED_IAM \\"
echo "     --parameters ParameterKey=EmailDomain,ParameterValue=cloudageglobal.com \\"
echo "       ParameterKey=EmailRecipient,ParameterValue=contracts \\"
echo "       ParameterKey=CreateSESIdentity,ParameterValue=false \\"
echo "     --region eu-north-1"
echo ""

echo -e "${GREEN}7. Verify${NC}"
echo "   kubectl get pods -n bedrock-agentcore"
echo "   kubectl get svc -n bedrock-agentcore  # Get LoadBalancer URL"
echo "   curl -X OPTIONS http://<LB_URL>:8000/mcp -H 'Origin: http://test.com'"
echo ""

# Environment
echo -e "${BLUE}Environment${NC}"
echo "   Account:   715840489033"
echo "   Region:    eu-north-1"
echo "   Model:     eu.amazon.nova-pro-v1:0 (Nova Pro via inference profile)"
echo "   Namespace: bedrock-agentcore"
echo "   Service:   mcp-server:8000 (LoadBalancer)"
echo "   ECR:       legal-doc-analyzer"
echo ""

# URLs (will be different on fresh deploy)
echo -e "${BLUE}Endpoints (check after deployment)${NC}"
echo "   MCP Server: kubectl get svc mcp-server -n bedrock-agentcore"
echo "   Web UI:     http://contract-analyzer-ui-715840489033.s3-website.eu-north-1.amazonaws.com"
echo "   Email:      contracts@cloudageglobal.com (optional, if email stack deployed)"
echo ""
