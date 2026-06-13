# Product Overview

Contract Risk Analyzer — an AI-powered contract analysis platform built on Amazon Bedrock AgentCore, MCP, and enterprise workflow tools.

## What It Does

- Analyzes contracts for risky clauses, missing protections, and financial exposure
- Supports hybrid analysis: fast rule-based scanning + deep AI reasoning (Nova Pro)
- Accepts documents via Web UI (drag-and-drop), REST API, or email
- Parses PDF, DOCX, and TXT files
- Stores all analysis results in DynamoDB for audit trail and dashboards
- Connects agents to tools through a managed Bedrock AgentCore Gateway

## Architecture

Three-layer design, each deployable independently:

1. **Agent Layer** — Bedrock agents (Strands, LangGraph, CrewAI) that reason and invoke tools
2. **Gateway Layer** — CloudFormation-managed stack handling IAM auth, logging, and MCP endpoint routing
3. **Tool Layer** — MCP server (FastMCP, Python) exposing stateless HTTP business tools

## Document Submission Channels

- **Web UI** — S3-hosted single-page app with drag-and-drop upload
- **REST API** — API Gateway + Lambda for programmatic integrations (optional stack)
- **Email** — SES → S3 → Lambda pipeline for passive contract intake (optional stack)

## Security

- API key authentication (X-API-Key header)
- Amazon Cognito JWT-based authentication for AgentCore runtime
- Credentials stored in AWS Secrets Manager (`mcp_server/cognito/credentials`)
- CORS locked to specific origins
- Rate limiting (30 req/min per IP)
- Non-root containers, read-only filesystem
- IAM role-based auth (no API keys for AWS service communication)
- SES receipt rule enforces TLS on inbound email connections

## Environment

- AWS Account: 715840489033
- Region: eu-north-1
- Model: eu.amazon.nova-pro-v1:0 (Nova Pro via EU inference profile)
- Service port: 8000
- DynamoDB table: contract-risk-analyses
- Email domain: cloudageglobal.com
- Email address: contracts@cloudageglobal.com
- MCP LB endpoint: http://aeaac719310e342aab2f3af4b86ec8ab-1681737310.eu-north-1.elb.amazonaws.com:8000/mcp
- Web UI: http://contract-analyzer-ui-715840489033.s3-website.eu-north-1.amazonaws.com
- SES sandbox mode (recipients must be verified)
