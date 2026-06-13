# Bedrock AgentCore Gateway Setup

## Gateway: MCP-Server

This document describes the configuration for the Bedrock AgentCore Gateway that connects the MCP server to Bedrock agents.

### Gateway Configuration

| Property | Value |
|----------|-------|
| **Gateway Name** | MCP-Server |
| **Target Type** | MCP server |
| **MCP Endpoint** | `http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp` |
| **MCP Listing Mode** | Default |
| **Outbound Auth** | IAM Role |
| **Region** | eu-north-1 |
| **VPC Security** | None |

### How to Create the Gateway

The gateway infrastructure is defined in `gateway_config.yaml` as a CloudFormation template. To provision it:

```bash
# Deploy the stack
aws cloudformation create-stack \
  --stack-name bedrock-agentcore-gateway-mcp \
  --template-body file://gateway_config.yaml \
  --region eu-north-1

# Monitor stack creation
aws cloudformation describe-stacks \
  --stack-name bedrock-agentcore-gateway-mcp \
  --region eu-north-1 \
  --query 'Stacks[0].StackStatus'

# Get stack outputs
aws cloudformation describe-stacks \
  --stack-name bedrock-agentcore-gateway-mcp \
  --region eu-north-1 \
  --query 'Stacks[0].Outputs'
```

This will create:
- IAM role with permissions for Bedrock AgentCore to invoke agents and log events
- CloudWatch log group for gateway execution logs

### Gateway Details

**MCP Endpoint**: The gateway targets the MCP server running at `http://mcp-server.bedrock-agentcore.svc.cluster.local:8000/mcp`, which exposes five business workflow tools:
- `summarize_text` - Generate business summaries
- `parse_document` - Parse PDF, DOCX, or TXT files into plain text
- `analyze_contract_risk` - Fast rule-based risk pattern matching (~50ms)
- `deep_analyze_contract` - Hybrid: rules (40%) + Nova Pro AI (60%) (~3-5s)
- `format_customer_response` - Create professional customer/stakeholder messages

**Authentication**: The gateway uses IAM role-based authentication (`AmazonBedrockAgentCoreSDKRuntime` service role) to securely communicate with the MCP server. No additional VPC security configuration is required for this setup.

### Connecting Agents to the Gateway

Once the gateway is created, agents can invoke the MCP server tools through the gateway:

1. Navigate to each agent's configuration in Bedrock AgentCore console
2. Add the MCP server as a tool provider
3. Reference the gateway endpoint in the agent's tool configuration

### Testing the Gateway

After provisioning the gateway:

1. Start the MCP server locally:
   ```bash
   cd mcp_server_project
   python mcp_server.py
   ```

2. Test an agent's ability to invoke gateway tools through the Bedrock console or API

3. Monitor gateway logs in CloudWatch:
   ```bash
   aws logs tail /aws/bedrock-agentcore/gateway/mcp-server --follow --region eu-north-1
   ```

### Updating Gateway Configuration

To modify gateway settings (e.g., different MCP endpoint), edit `gateway_config.yaml` and update the CloudFormation stack:

```bash
aws cloudformation update-stack \
  --stack-name bedrock-agentcore-gateway-mcp \
  --template-body file://gateway_config.yaml \
  --region eu-north-1

# Monitor stack update
aws cloudformation describe-stacks \
  --stack-name bedrock-agentcore-gateway-mcp \
  --region eu-north-1 \
  --query 'Stacks[0].StackStatus'
```
