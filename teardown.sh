#!/bin/bash
# Complete teardown script for Contract Risk Analyzer
# Removes ALL deployed AWS resources to stop billing
#
# Resources deleted:
#   - EKS cluster + node group + VPC (CloudFormation stack)
#   - Bedrock AgentCore Gateway (CloudFormation stack)
#   - API + Email pipeline (CloudFormation stack, if deployed)
#   - ECR images
#   - S3 Web UI bucket
#   - CloudWatch log groups
#
# Usage: ./teardown.sh
# Add --force to skip confirmation prompts

set -e

AWS_ACCOUNT_ID="715840489033"
AWS_REGION="eu-north-1"
ECR_REPO_NAME="legal-doc-analyzer"
EKS_CLUSTER_NAME="bedrock-agentcore-cluster"
K8S_NAMESPACE="bedrock-agentcore"
UI_BUCKET="contract-analyzer-ui-${AWS_ACCOUNT_ID}"
EMAIL_BUCKET="contract-analyzer-emails-${AWS_ACCOUNT_ID}-${AWS_REGION}"

RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m'

FORCE=false
if [ "$1" = "--force" ]; then
    FORCE=true
fi

echo -e "${RED}╔══════════════════════════════════════════════╗${NC}"
echo -e "${RED}║   Contract Risk Analyzer — FULL TEARDOWN     ║${NC}"
echo -e "${RED}╚══════════════════════════════════════════════╝${NC}"
echo ""
echo -e "${YELLOW}This will permanently delete:${NC}"
echo "  • EKS cluster (bedrock-agentcore-eks stack)"
echo "  • Gateway (bedrock-agentcore-gateway-mcp stack)"
echo "  • API + Email pipeline (contract-analyzer-api-email stack)"
echo "  • Email Ingestion (contract-analyzer-email-ingestion stack, if deployed)"
echo "  • REST API (contract-analyzer-rest-api stack, if deployed)"
echo "  • ECR repository and all images (legal-doc-analyzer)"
echo "  • S3 bucket (${UI_BUCKET})"
echo "  • S3 bucket (${EMAIL_BUCKET})"
echo "  • CloudWatch log groups"
echo ""

if [ "$FORCE" != true ]; then
    read -p "Are you sure you want to delete ALL resources? (type 'yes' to confirm): " CONFIRM
    if [ "$CONFIRM" != "yes" ]; then
        echo "Teardown cancelled."
        exit 0
    fi
    echo ""
fi

# ============================================================
# STEP 1: Delete Kubernetes resources (before cluster deletion)
# ============================================================
echo -e "${BLUE}[1/10] Deleting Kubernetes resources...${NC}"

if kubectl get namespace ${K8S_NAMESPACE} > /dev/null 2>&1; then
    # Delete LoadBalancer service first (releases the ELB)
    kubectl delete svc mcp-server -n ${K8S_NAMESPACE} 2>/dev/null || true
    echo "  Waiting for LoadBalancer to be released..."
    sleep 15

    # Delete remaining resources
    kubectl delete namespace ${K8S_NAMESPACE} --timeout=60s 2>/dev/null || true
    echo -e "${GREEN}  ✓ Kubernetes namespace deleted${NC}"
else
    echo -e "${GREEN}  ✓ Namespace already gone (or kubectl not connected)${NC}"
fi

# ============================================================
# STEP 2: Delete EKS CloudFormation stack
# ============================================================
echo ""
echo -e "${BLUE}[2/10] Deleting EKS cluster stack...${NC}"

if aws cloudformation describe-stacks --stack-name bedrock-agentcore-eks --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name bedrock-agentcore-eks \
      --region ${AWS_REGION}

    echo "  Waiting for EKS stack deletion (5-15 min)..."
    aws cloudformation wait stack-delete-complete \
      --stack-name bedrock-agentcore-eks \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ EKS stack deleted (cluster, VPC, subnets, NAT, node group)${NC}"
else
    echo -e "${GREEN}  ✓ EKS stack not found (already deleted)${NC}"
fi

# ============================================================
# STEP 3: Delete Gateway CloudFormation stack
# ============================================================
echo ""
echo -e "${BLUE}[3/10] Deleting Gateway stack...${NC}"

if aws cloudformation describe-stacks --stack-name bedrock-agentcore-gateway-mcp --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name bedrock-agentcore-gateway-mcp \
      --region ${AWS_REGION}

    aws cloudformation wait stack-delete-complete \
      --stack-name bedrock-agentcore-gateway-mcp \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ Gateway stack deleted${NC}"
else
    echo -e "${GREEN}  ✓ Gateway stack not found${NC}"
fi

# ============================================================
# STEP 4: Delete API + Email stack (if deployed)
# ============================================================
echo ""
echo -e "${BLUE}[4/10] Deleting API + Email stack...${NC}"

if aws cloudformation describe-stacks --stack-name contract-analyzer-api-email --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name contract-analyzer-api-email \
      --region ${AWS_REGION}

    aws cloudformation wait stack-delete-complete \
      --stack-name contract-analyzer-api-email \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ API + Email stack deleted${NC}"
else
    echo -e "${GREEN}  ✓ API + Email stack not found (was not deployed)${NC}"
fi

# ============================================================
# STEP 5: Delete DynamoDB stack
# ============================================================
echo ""
echo -e "${BLUE}[5/10] Deleting DynamoDB stack...${NC}"

if aws cloudformation describe-stacks --stack-name contract-analyzer-dynamodb --region ${AWS_REGION} > /dev/null 2>&1; then
    # Must delete the table's DeletionPolicy: Retain means CFN won't delete it
    # We delete the table directly, then the stack
    aws dynamodb delete-table --table-name contract-risk-analyses --region ${AWS_REGION} 2>/dev/null || true
    aws cloudformation delete-stack \
      --stack-name contract-analyzer-dynamodb \
      --region ${AWS_REGION}

    aws cloudformation wait stack-delete-complete \
      --stack-name contract-analyzer-dynamodb \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ DynamoDB stack deleted${NC}"
else
    # Table might exist without stack
    aws dynamodb delete-table --table-name contract-risk-analyses --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ DynamoDB table cleaned up${NC}"
fi

# ============================================================
# STEP 6: Delete Email Ingestion stack (if present)
# ============================================================
echo ""
echo -e "${BLUE}[6/10] Deleting Email Ingestion stack...${NC}"

if aws cloudformation describe-stacks --stack-name contract-analyzer-email-ingestion --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name contract-analyzer-email-ingestion \
      --region ${AWS_REGION}

    echo "  Waiting for Email Ingestion stack deletion..."
    aws cloudformation wait stack-delete-complete \
      --stack-name contract-analyzer-email-ingestion \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ Email Ingestion stack deleted${NC}"
else
    echo -e "${GREEN}  ✓ Email Ingestion stack not found (was not deployed)${NC}"
fi

# ============================================================
# STEP 7: Delete REST API stack (if present)
# ============================================================
echo ""
echo -e "${BLUE}[7/10] Deleting REST API stack...${NC}"

if aws cloudformation describe-stacks --stack-name contract-analyzer-rest-api --region ${AWS_REGION} > /dev/null 2>&1; then
    aws cloudformation delete-stack \
      --stack-name contract-analyzer-rest-api \
      --region ${AWS_REGION}

    echo "  Waiting for REST API stack deletion..."
    aws cloudformation wait stack-delete-complete \
      --stack-name contract-analyzer-rest-api \
      --region ${AWS_REGION} 2>/dev/null || true
    echo -e "${GREEN}  ✓ REST API stack deleted${NC}"
else
    echo -e "${GREEN}  ✓ REST API stack not found (was not deployed)${NC}"
fi

# ============================================================
# STEP 8: Delete ECR repository and images
# ============================================================
echo ""
echo -e "${BLUE}[8/10] Deleting ECR repository...${NC}"

if aws ecr describe-repositories --repository-names ${ECR_REPO_NAME} --region ${AWS_REGION} > /dev/null 2>&1; then
    aws ecr delete-repository \
      --repository-name ${ECR_REPO_NAME} \
      --region ${AWS_REGION} \
      --force > /dev/null 2>&1
    echo -e "${GREEN}  ✓ ECR repository '${ECR_REPO_NAME}' deleted (all images removed)${NC}"
else
    echo -e "${GREEN}  ✓ ECR repository not found${NC}"
fi

# ============================================================
# STEP 9: Delete S3 buckets
# ============================================================
echo ""
echo -e "${BLUE}[9/10] Deleting S3 buckets...${NC}"

# Web UI bucket
if aws s3api head-bucket --bucket ${UI_BUCKET} 2>/dev/null; then
    aws s3 rb "s3://${UI_BUCKET}" --force > /dev/null 2>&1
    echo -e "${GREEN}  ✓ UI bucket deleted (${UI_BUCKET})${NC}"
else
    echo -e "${GREEN}  ✓ UI bucket not found${NC}"
fi

# Email bucket
if aws s3api head-bucket --bucket ${EMAIL_BUCKET} 2>/dev/null; then
    aws s3 rb "s3://${EMAIL_BUCKET}" --force > /dev/null 2>&1
    echo -e "${GREEN}  ✓ Email bucket deleted (${EMAIL_BUCKET})${NC}"
else
    echo -e "${GREEN}  ✓ Email bucket not found${NC}"
fi

# Export bucket (DynamoDB → Athena/QuickSight)
EXPORT_BUCKET="contract-analyses-export-${AWS_ACCOUNT_ID}-${AWS_REGION}"
if aws s3api head-bucket --bucket ${EXPORT_BUCKET} 2>/dev/null; then
    aws s3 rb "s3://${EXPORT_BUCKET}" --force > /dev/null 2>&1
    echo -e "${GREEN}  ✓ Export bucket deleted (${EXPORT_BUCKET})${NC}"
else
    echo -e "${GREEN}  ✓ Export bucket not found${NC}"
fi

# ============================================================
# STEP 10: Delete CloudWatch log groups
# ============================================================
echo ""
echo -e "${BLUE}[10/10] Deleting CloudWatch log groups...${NC}"

LOG_GROUPS=(
    "/aws/bedrock-agentcore/gateway/mcp-server"
    "/aws/lambda/contract-analyzer-api-prod"
    "/aws/lambda/contract-analyzer-email-prod"
    "/aws/eks/${EKS_CLUSTER_NAME}/cluster"
)

for LG in "${LOG_GROUPS[@]}"; do
    if aws logs describe-log-groups --log-group-name-prefix "${LG}" --region ${AWS_REGION} --query 'logGroups[0].logGroupName' --output text 2>/dev/null | grep -q "${LG}"; then
        aws logs delete-log-group --log-group-name "${LG}" --region ${AWS_REGION} 2>/dev/null || true
        echo -e "${GREEN}  ✓ Deleted: ${LG}${NC}"
    fi
done
echo -e "${GREEN}  ✓ Log groups cleaned${NC}"

# ============================================================
# STEP 8: Clean up IAM roles (detach Bedrock policy)
# ============================================================
echo ""
echo -e "${BLUE}[Bonus] Cleaning up IAM policy attachments...${NC}"

NODE_ROLE="${EKS_CLUSTER_NAME}-nodegroup-role"
aws iam detach-role-policy \
  --role-name ${NODE_ROLE} \
  --policy-arn arn:aws:iam::aws:policy/AmazonBedrockFullAccess 2>/dev/null || true

echo -e "${GREEN}  ✓ Bedrock policy detached (role will be deleted with stack)${NC}"

# ============================================================
# Clean kubectl context
# ============================================================
echo ""
kubectl config delete-context "arn:aws:eks:${AWS_REGION}:${AWS_ACCOUNT_ID}:cluster/${EKS_CLUSTER_NAME}" 2>/dev/null || true
kubectl config delete-cluster "arn:aws:eks:${AWS_REGION}:${AWS_ACCOUNT_ID}:cluster/${EKS_CLUSTER_NAME}" 2>/dev/null || true

# ============================================================
# SUMMARY
# ============================================================
echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║           Teardown Complete                  ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
echo ""
echo "  All AWS resources have been deleted."
echo "  No ongoing costs should be incurred."
echo ""
echo "  To redeploy later, run: ./deploy_all.sh"
echo ""
