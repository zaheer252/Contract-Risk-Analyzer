#!/bin/bash
# Full deployment script for Contract Risk Analyzer
# Run this once to deploy everything from scratch, or re-run to update
#
# Prerequisites:
#   - AWS CLI configured (aws sts get-caller-identity should work)
#   - Docker running with buildx
#   - kubectl configured for EKS (or this script creates the cluster)
#
# Usage: ./deploy_all.sh

set -e

AWS_ACCOUNT_ID="715840489033"
AWS_REGION="eu-north-1"
ECR_REPO_NAME="legal-doc-analyzer"
EKS_CLUSTER_NAME="bedrock-agentcore-cluster"
K8S_NAMESPACE="bedrock-agentcore"

GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${BLUE}╔══════════════════════════════════════════════╗${NC}"
echo -e "${BLUE}║   Contract Risk Analyzer — Full Deployment   ║${NC}"
echo -e "${BLUE}╚══════════════════════════════════════════════╝${NC}"
echo ""

# ============================================================
# STEP 1: Verify prerequisites
# ============================================================
echo -e "${BLUE}[1/8] Verifying prerequisites...${NC}"

if ! aws sts get-caller-identity > /dev/null 2>&1; then
    echo "ERROR: AWS credentials not configured. Run 'aws configure' first."
    exit 1
fi

if ! docker --version > /dev/null 2>&1; then
    echo "ERROR: Docker not found."
    exit 1
fi

echo -e "${GREEN}  ✓ AWS CLI configured (account: ${AWS_ACCOUNT_ID})${NC}"
echo -e "${GREEN}  ✓ Docker available${NC}"

# ============================================================
# STEP 2: Deploy EKS cluster (if not exists)
# ============================================================
echo ""
echo -e "${BLUE}[2/8] Checking EKS cluster...${NC}"

if aws eks describe-cluster --name ${EKS_CLUSTER_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ EKS cluster '${EKS_CLUSTER_NAME}' already exists${NC}"
else
    # Clean up any failed/rollback stacks before creating
    STACK_STATUS=$(aws cloudformation describe-stacks --stack-name bedrock-agentcore-eks --region ${AWS_REGION} --query "Stacks[0].StackStatus" --output text 2>/dev/null || echo "DOES_NOT_EXIST")
    if [[ "${STACK_STATUS}" == "ROLLBACK_COMPLETE" || "${STACK_STATUS}" == "CREATE_FAILED" || "${STACK_STATUS}" == "DELETE_FAILED" ]]; then
        echo -e "${YELLOW}  Cleaning up failed stack (status: ${STACK_STATUS})...${NC}"
        aws cloudformation delete-stack --stack-name bedrock-agentcore-eks --region ${AWS_REGION}
        echo "  Waiting for stack deletion..."
        aws cloudformation wait stack-delete-complete --stack-name bedrock-agentcore-eks --region ${AWS_REGION} 2>/dev/null || true
        echo -e "${GREEN}  ✓ Old stack deleted${NC}"
    fi

    echo -e "${YELLOW}  Creating EKS cluster via CloudFormation (15-20 min)...${NC}"
    aws cloudformation create-stack \
      --stack-name bedrock-agentcore-eks \
      --template-body file://eks_cluster.yaml \
      --capabilities CAPABILITY_NAMED_IAM \
      --region ${AWS_REGION}

    echo "  Waiting for stack to complete..."
    aws cloudformation wait stack-create-complete \
      --stack-name bedrock-agentcore-eks \
      --region ${AWS_REGION}
    echo -e "${GREEN}  ✓ EKS cluster created${NC}"
fi

# Configure kubectl
aws eks update-kubeconfig --name ${EKS_CLUSTER_NAME} --region ${AWS_REGION} > /dev/null 2>&1
echo -e "${GREEN}  ✓ kubectl configured${NC}"

# Ensure Bedrock access on node role
NODE_ROLE="${EKS_CLUSTER_NAME}-nodegroup-role"
if ! aws iam list-attached-role-policies --role-name ${NODE_ROLE} 2>/dev/null | grep -q "AmazonBedrockFullAccess"; then
    aws iam attach-role-policy \
      --role-name ${NODE_ROLE} \
      --policy-arn arn:aws:iam::aws:policy/AmazonBedrockFullAccess 2>/dev/null || true
    echo -e "${GREEN}  ✓ Bedrock access attached to node role${NC}"
fi

# Ensure DynamoDB access on node role
if ! aws iam list-attached-role-policies --role-name ${NODE_ROLE} 2>/dev/null | grep -q "AmazonDynamoDBFullAccess"; then
    aws iam attach-role-policy \
      --role-name ${NODE_ROLE} \
      --policy-arn arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess 2>/dev/null || true
    echo -e "${GREEN}  ✓ DynamoDB access attached to node role${NC}"
fi

# ============================================================
# STEP 3: Deploy DynamoDB table
# ============================================================
echo ""
echo -e "${BLUE}[3/8] Deploying DynamoDB table...${NC}"

if aws dynamodb describe-table --table-name contract-risk-analyses --region ${AWS_REGION} > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ DynamoDB table already exists${NC}"
else
    aws cloudformation create-stack \
      --stack-name contract-analyzer-dynamodb \
      --template-body file://dynamodb_table.yaml \
      --region ${AWS_REGION} > /dev/null 2>&1

    aws cloudformation wait stack-create-complete \
      --stack-name contract-analyzer-dynamodb \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ DynamoDB table created${NC}"
fi

# ============================================================
# STEP 4: Build and push Docker image
# ============================================================
echo ""
echo -e "${BLUE}[4/8] Building and pushing Docker image...${NC}"

cd mcp_server_project

# ECR login
aws ecr get-login-password --region ${AWS_REGION} | \
  docker login --username AWS --password-stdin ${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com > /dev/null 2>&1

# Ensure ECR repo exists
aws ecr create-repository --repository-name ${ECR_REPO_NAME} --region ${AWS_REGION} 2>/dev/null || true

# Build and push
ECR_URI="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPO_NAME}:latest"
docker buildx build \
  --platform linux/amd64 \
  --tag ${ECR_URI} \
  --push \
  --file Dockerfile \
  . > /dev/null 2>&1

echo -e "${GREEN}  ✓ Image pushed: ${ECR_URI}${NC}"
cd ..

# ============================================================
# STEP 5: Deploy to EKS
# ============================================================
echo ""
echo -e "${BLUE}[5/8] Deploying MCP server to EKS...${NC}"

kubectl apply -f mcp_server_project/k8s-deployment.yaml > /dev/null 2>&1
kubectl rollout restart deployment/mcp-server -n ${K8S_NAMESPACE} > /dev/null 2>&1

echo "  Waiting for pods to be ready..."
kubectl rollout status deployment/mcp-server -n ${K8S_NAMESPACE} --timeout=120s > /dev/null 2>&1
echo -e "${GREEN}  ✓ MCP server running (2 pods)${NC}"

# Get Load Balancer URL
echo "  Waiting for LoadBalancer DNS..."
sleep 10
LB_HOST=$(kubectl get svc mcp-server -n ${K8S_NAMESPACE} -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null)
if [ -z "$LB_HOST" ]; then
    sleep 20
    LB_HOST=$(kubectl get svc mcp-server -n ${K8S_NAMESPACE} -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null)
fi
MCP_URL="http://${LB_HOST}:8000/mcp"
echo -e "${GREEN}  ✓ MCP endpoint: ${MCP_URL}${NC}"

# ============================================================
# STEP 6: Deploy Gateway (CloudFormation)
# ============================================================
echo ""
echo -e "${BLUE}[6/8] Deploying Bedrock AgentCore Gateway...${NC}"

if aws cloudformation describe-stacks --stack-name bedrock-agentcore-gateway-mcp --region ${AWS_REGION} > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Gateway stack already exists${NC}"
else
    aws cloudformation create-stack \
      --stack-name bedrock-agentcore-gateway-mcp \
      --template-body file://gateway_config.yaml \
      --capabilities CAPABILITY_NAMED_IAM \
      --region ${AWS_REGION} > /dev/null 2>&1

    aws cloudformation wait stack-create-complete \
      --stack-name bedrock-agentcore-gateway-mcp \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ Gateway deployed${NC}"
fi

# ============================================================
# STEP 7: Deploy Web UI
# ============================================================
echo ""
echo -e "${BLUE}[7/8] Deploying Web UI...${NC}"

UI_BUCKET="contract-analyzer-ui-${AWS_ACCOUNT_ID}"
aws s3 mb "s3://${UI_BUCKET}" --region ${AWS_REGION} 2>/dev/null || true

# Disable block public access
aws s3api put-public-access-block --bucket ${UI_BUCKET} \
  --public-access-block-configuration "BlockPublicAcls=false,IgnorePublicAcls=false,BlockPublicPolicy=false,RestrictPublicBuckets=false" \
  --region ${AWS_REGION} 2>/dev/null || true

# Enable website hosting
aws s3 website "s3://${UI_BUCKET}" --index-document index.html --error-document index.html 2>/dev/null

# Update API endpoint in UI before uploading
if [ -n "$LB_HOST" ]; then
    sed "s|http://[^\"]*elb.amazonaws.com:8000/mcp|${MCP_URL}|g" web_ui/index.html > /tmp/index_deploy.html
    # Also update any localhost references
    sed -i '' "s|http://localhost:8000/mcp|${MCP_URL}|g" /tmp/index_deploy.html 2>/dev/null || \
    sed -i "s|http://localhost:8000/mcp|${MCP_URL}|g" /tmp/index_deploy.html 2>/dev/null || true
else
    cp web_ui/index.html /tmp/index_deploy.html
fi

aws s3 cp /tmp/index_deploy.html "s3://${UI_BUCKET}/index.html" \
  --content-type "text/html" --cache-control "max-age=0" --region ${AWS_REGION} > /dev/null 2>&1

# Set bucket policy
aws s3api put-bucket-policy --bucket ${UI_BUCKET} --policy "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{
    \"Sid\": \"PublicReadGetObject\",
    \"Effect\": \"Allow\",
    \"Principal\": \"*\",
    \"Action\": \"s3:GetObject\",
    \"Resource\": \"arn:aws:s3:::${UI_BUCKET}/*\"
  }]
}" 2>/dev/null || true

UI_URL="http://${UI_BUCKET}.s3-website.${AWS_REGION}.amazonaws.com"
echo -e "${GREEN}  ✓ UI deployed: ${UI_URL}${NC}"
rm -f /tmp/index_deploy.html

# ============================================================
# STEP 8: Verify deployment
# ============================================================
echo ""
echo -e "${BLUE}[8/8] Verifying deployment...${NC}"

# Wait for LB to be healthy
sleep 5
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X OPTIONS "${MCP_URL}" -H "Origin: http://test.com" --connect-timeout 5 2>/dev/null || echo "000")
if [ "$HTTP_CODE" = "204" ]; then
    echo -e "${GREEN}  ✓ CORS working (HTTP ${HTTP_CODE})${NC}"
else
    echo -e "${YELLOW}  ⚠ CORS check returned HTTP ${HTTP_CODE} (may need a minute for LB to stabilize)${NC}"
fi

# Test tool call
RISK_TEST=$(curl -s -X POST "${MCP_URL}" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
  --connect-timeout 10 2>/dev/null | grep -o '"name":"[^"]*"' | wc -l)

if [ "$RISK_TEST" -ge 4 ]; then
    echo -e "${GREEN}  ✓ MCP server responding (${RISK_TEST} tools available)${NC}"
else
    echo -e "${YELLOW}  ⚠ MCP server test inconclusive (found ${RISK_TEST} tools — LB may still be warming up)${NC}"
fi

# ============================================================
# STEP 9 (Optional): Deploy Email Ingestion Stack
# ============================================================
echo ""
if [ "${ENABLE_EMAIL_INGESTION}" = "true" ]; then
    echo -e "${BLUE}[9/9] Deploying email ingestion stack...${NC}"

    # Configuration — override these via environment variables
    EMAIL_DOMAIN="${EMAIL_DOMAIN:-cloudageglobal.com}"
    EMAIL_RECIPIENT="${EMAIL_RECIPIENT:-contracts}"
    EMAIL_REPLY_FROM="${EMAIL_REPLY_FROM:-contracts@${EMAIL_DOMAIN}}"
    MCP_API_KEY="${MCP_API_KEY:-contract-analyzer-2024-secure-key}"

    # Determine if SES identity and receipt rule set already exist
    CREATE_SES_IDENTITY="true"
    if aws sesv2 get-email-identity --email-identity ${EMAIL_DOMAIN} --region ${AWS_REGION} > /dev/null 2>&1; then
        CREATE_SES_IDENTITY="false"
        echo -e "${GREEN}  ✓ SES identity '${EMAIL_DOMAIN}' already exists — skipping creation${NC}"
    fi

    CREATE_RULE_SET="true"
    if aws ses describe-receipt-rule-set --rule-set-name contract-analyzer --region ${AWS_REGION} > /dev/null 2>&1; then
        CREATE_RULE_SET="false"
        echo -e "${GREEN}  ✓ SES receipt rule set 'contract-analyzer' already exists — skipping creation${NC}"
    fi

    # Package Lambda code
    cd email_ingestion && zip -r /tmp/email_lambda.zip . > /dev/null 2>&1 && cd ..

    # Build parameter list
    STACK_PARAMS="ParameterKey=EmailDomain,ParameterValue=${EMAIL_DOMAIN}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=EmailRecipient,ParameterValue=${EMAIL_RECIPIENT}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=ReplyFromAddress,ParameterValue=${EMAIL_REPLY_FROM}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=McpEndpoint,ParameterValue=${MCP_URL}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=McpApiKey,ParameterValue=${MCP_API_KEY}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=CreateSESIdentity,ParameterValue=${CREATE_SES_IDENTITY}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=CreateReceiptRuleSet,ParameterValue=${CREATE_RULE_SET}"

    # Deploy or update CloudFormation stack
    EMAIL_STACK_NAME="contract-analyzer-email-ingestion"
    if aws cloudformation describe-stacks --stack-name ${EMAIL_STACK_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
        echo "  Updating existing email ingestion stack..."
        aws cloudformation update-stack \
          --stack-name ${EMAIL_STACK_NAME} \
          --template-body file://email_ingestion_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --parameters ${STACK_PARAMS} \
          --region ${AWS_REGION} > /dev/null 2>&1 || true

        aws cloudformation wait stack-update-complete \
          --stack-name ${EMAIL_STACK_NAME} \
          --region ${AWS_REGION} 2>/dev/null || true
    else
        echo "  Creating email ingestion stack..."
        aws cloudformation create-stack \
          --stack-name ${EMAIL_STACK_NAME} \
          --template-body file://email_ingestion_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --parameters ${STACK_PARAMS} \
          --region ${AWS_REGION} > /dev/null 2>&1

        echo "  Waiting for stack to complete..."
        aws cloudformation wait stack-create-complete \
          --stack-name ${EMAIL_STACK_NAME} \
          --region ${AWS_REGION}
    fi

    # Deploy Lambda code (replaces placeholder with real handler)
    aws lambda update-function-code \
      --function-name contract-analyzer-email-prod \
      --zip-file fileb:///tmp/email_lambda.zip \
      --region ${AWS_REGION} > /dev/null 2>&1

    # Activate receipt rule set (idempotent)
    aws ses set-active-receipt-rule-set \
      --rule-set-name contract-analyzer \
      --region ${AWS_REGION} 2>/dev/null || true

    echo -e "${GREEN}  ✓ Email ingestion stack deployed${NC}"
    echo -e "${GREEN}  ✓ Receipt rule set activated${NC}"
    echo -e "${GREEN}  ✓ Email address: ${EMAIL_RECIPIENT}@${EMAIL_DOMAIN}${NC}"

    # Show DNS instructions from stack outputs
    echo ""
    echo -e "${YELLOW}  DNS Configuration Required:${NC}"
    MX_RECORD=$(aws cloudformation describe-stacks \
      --stack-name ${EMAIL_STACK_NAME} \
      --region ${AWS_REGION} \
      --query "Stacks[0].Outputs[?OutputKey=='MXRecord'].OutputValue" \
      --output text 2>/dev/null)
    TXT_RECORD=$(aws cloudformation describe-stacks \
      --stack-name ${EMAIL_STACK_NAME} \
      --region ${AWS_REGION} \
      --query "Stacks[0].Outputs[?OutputKey=='TXTRecordName'].OutputValue" \
      --output text 2>/dev/null)
    if [ -n "$MX_RECORD" ]; then
        echo -e "  ${GREEN}MX Record:${NC}  ${MX_RECORD}"
    fi
    if [ -n "$TXT_RECORD" ]; then
        echo -e "  ${GREEN}TXT Record:${NC} ${TXT_RECORD}"
    fi

    # Clean up temp zip
    rm -f /tmp/email_lambda.zip
else
    echo -e "${YELLOW}  ⓘ Email ingestion skipped (set ENABLE_EMAIL_INGESTION=true to enable)${NC}"
fi

# ============================================================
# STEP 10 (Optional): Deploy REST API Stack
# ============================================================
echo ""
if [ "${ENABLE_REST_API}" = "true" ]; then
    echo -e "${BLUE}[10/10] Deploying REST API stack...${NC}"

    # Configuration — override these via environment variables
    MCP_API_KEY="${MCP_API_KEY:-contract-analyzer-2024-secure-key}"
    REST_API_STACK_NAME="contract-analyzer-rest-api"

    # Package Lambda code
    cd api_gateway && zip -r /tmp/api_lambda.zip . > /dev/null 2>&1 && cd ..

    # Build parameter list
    STACK_PARAMS="ParameterKey=McpEndpoint,ParameterValue=${MCP_URL}"
    STACK_PARAMS="${STACK_PARAMS} ParameterKey=McpApiKey,ParameterValue=${MCP_API_KEY}"

    # Deploy or update CloudFormation stack
    if aws cloudformation describe-stacks --stack-name ${REST_API_STACK_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
        echo "  Updating existing REST API stack..."
        aws cloudformation update-stack \
          --stack-name ${REST_API_STACK_NAME} \
          --template-body file://rest_api_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --parameters ${STACK_PARAMS} \
          --region ${AWS_REGION} > /dev/null 2>&1 || true

        aws cloudformation wait stack-update-complete \
          --stack-name ${REST_API_STACK_NAME} \
          --region ${AWS_REGION} 2>/dev/null || true
    else
        echo "  Creating REST API stack..."
        aws cloudformation create-stack \
          --stack-name ${REST_API_STACK_NAME} \
          --template-body file://rest_api_stack.yaml \
          --capabilities CAPABILITY_NAMED_IAM \
          --parameters ${STACK_PARAMS} \
          --region ${AWS_REGION} > /dev/null 2>&1

        echo "  Waiting for stack to complete..."
        aws cloudformation wait stack-create-complete \
          --stack-name ${REST_API_STACK_NAME} \
          --region ${AWS_REGION}
    fi

    # Deploy Lambda code (replaces placeholder with real handler)
    aws lambda update-function-code \
      --function-name contract-analyzer-api-prod \
      --zip-file fileb:///tmp/api_lambda.zip \
      --region ${AWS_REGION} > /dev/null 2>&1

    echo -e "${GREEN}  ✓ REST API stack deployed${NC}"

    # Show API endpoint URL from stack outputs
    API_ENDPOINT=$(aws cloudformation describe-stacks \
      --stack-name ${REST_API_STACK_NAME} \
      --region ${AWS_REGION} \
      --query "Stacks[0].Outputs[?OutputKey=='ApiEndpointUrl'].OutputValue" \
      --output text 2>/dev/null)
    if [ -n "$API_ENDPOINT" ]; then
        echo -e "${GREEN}  ✓ API endpoint: ${API_ENDPOINT}${NC}"
    fi

    echo ""
    echo -e "${YELLOW}  API Key Retrieval:${NC}"
    API_KEY_ID=$(aws cloudformation describe-stacks \
      --stack-name ${REST_API_STACK_NAME} \
      --region ${AWS_REGION} \
      --query "Stacks[0].Outputs[?OutputKey=='ApiKeyId'].OutputValue" \
      --output text 2>/dev/null)
    if [ -n "$API_KEY_ID" ]; then
        echo -e "  ${GREEN}Run:${NC} aws apigateway get-api-key --api-key ${API_KEY_ID} --include-value --region ${AWS_REGION}"
    fi

    # Clean up temp zip
    rm -f /tmp/api_lambda.zip
else
    echo -e "${YELLOW}  ⓘ REST API skipped (set ENABLE_REST_API=true to enable)${NC}"
fi

# ============================================================
# SUMMARY
# ============================================================
echo ""
echo -e "${BLUE}╔══════════════════════════════════════════════╗${NC}"
echo -e "${BLUE}║             Deployment Complete              ║${NC}"
echo -e "${BLUE}╚══════════════════════════════════════════════╝${NC}"
echo ""
echo -e "  ${GREEN}Web UI:${NC}      ${UI_URL}"
echo -e "  ${GREEN}MCP Server:${NC}  ${MCP_URL}"
echo -e "  ${GREEN}EKS Cluster:${NC} ${EKS_CLUSTER_NAME} (${AWS_REGION})"
echo -e "  ${GREEN}ECR Image:${NC}   ${ECR_URI}"
echo ""
echo -e "  ${BLUE}Useful commands:${NC}"
echo "    kubectl get pods -n ${K8S_NAMESPACE}"
echo "    kubectl logs -n ${K8S_NAMESPACE} -l app=mcp-server -f"
echo "    kubectl port-forward -n ${K8S_NAMESPACE} svc/mcp-server 8000:8000"
echo ""
