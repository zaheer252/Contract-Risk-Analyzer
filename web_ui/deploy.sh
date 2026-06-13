#!/bin/bash
# Deploy Web UI to S3 + CloudFront
# Usage: ./deploy.sh

set -e

AWS_REGION="eu-north-1"
BUCKET_NAME="contract-analyzer-ui-715840489033"

GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}=== Contract Analyzer Web UI Deployment ===${NC}"

# Create S3 bucket for static hosting
echo -e "${BLUE}Creating S3 bucket...${NC}"
aws s3 mb "s3://${BUCKET_NAME}" --region ${AWS_REGION} 2>/dev/null || echo "Bucket already exists"

# Enable static website hosting
aws s3 website "s3://${BUCKET_NAME}" \
  --index-document index.html \
  --error-document index.html

# Upload files
echo -e "${BLUE}Uploading UI files...${NC}"
aws s3 sync . "s3://${BUCKET_NAME}" \
  --exclude "*.sh" \
  --exclude ".DS_Store" \
  --cache-control "max-age=3600" \
  --content-type "text/html" \
  --region ${AWS_REGION}

# Set public read policy (for static hosting without CloudFront)
echo -e "${BLUE}Setting bucket policy...${NC}"
aws s3api put-bucket-policy --bucket ${BUCKET_NAME} --policy "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{
    \"Sid\": \"PublicReadGetObject\",
    \"Effect\": \"Allow\",
    \"Principal\": \"*\",
    \"Action\": \"s3:GetObject\",
    \"Resource\": \"arn:aws:s3:::${BUCKET_NAME}/*\"
  }]
}"

WEBSITE_URL="http://${BUCKET_NAME}.s3-website.${AWS_REGION}.amazonaws.com"
echo -e "${GREEN}✓ Deployed successfully!${NC}"
echo -e "${GREEN}✓ URL: ${WEBSITE_URL}${NC}"
echo ""
echo -e "${BLUE}Next steps:${NC}"
echo "  1. Open ${WEBSITE_URL} in your browser"
echo "  2. Set the API endpoint to your API Gateway URL or MCP server"
echo "  3. Upload a contract and analyze"
echo ""
echo "  For CloudFront (HTTPS + caching), add a distribution pointing to this bucket."
