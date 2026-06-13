#!/bin/bash
# Build and push MCP server image for amd64 architecture
# Run this script on macOS to build for Linux amd64 (EKS)

set -e

# Configuration
AWS_ACCOUNT_ID="715840489033"
AWS_REGION="eu-north-1"
ECR_REPO_NAME="legal-doc-analyzer"
IMAGE_TAG="latest"

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}=== MCP Server amd64 Docker Build ===${NC}"

# Step 1: Ensure docker buildx is available (for cross-platform builds on macOS)
echo -e "${BLUE}Checking Docker buildx availability...${NC}"
if ! docker buildx --version > /dev/null 2>&1; then
    echo "docker buildx not found. Installing..."
    docker buildx create --use --name multiarch-builder
fi

# Step 2: Create ECR repository if it doesn't exist
echo -e "${BLUE}Ensuring ECR repository exists...${NC}"
aws ecr create-repository \
  --repository-name ${ECR_REPO_NAME} \
  --region ${AWS_REGION} 2>/dev/null || echo "Repository already exists"

# Step 3: Get ECR login token
echo -e "${BLUE}Logging into ECR...${NC}"
aws ecr get-login-password --region ${AWS_REGION} | \
  docker login --username AWS --password-stdin ${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com

# Step 4: Build for amd64 architecture
ECR_URI="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPO_NAME}:${IMAGE_TAG}"

echo -e "${BLUE}Building Docker image for amd64 (linux/amd64)...${NC}"
echo "Image URI: ${ECR_URI}"

docker buildx build \
  --platform linux/amd64 \
  --tag ${ECR_URI} \
  --push \
  --file Dockerfile \
  .

echo -e "${GREEN}✓ Image built and pushed successfully!${NC}"
echo -e "${GREEN}✓ Image available at: ${ECR_URI}${NC}"

# Step 5: Display image info
echo -e "${BLUE}Image details:${NC}"
aws ecr describe-images \
  --repository-name ${ECR_REPO_NAME} \
  --region ${AWS_REGION} \
  --query 'imageDetails[0]' | jq '.'
