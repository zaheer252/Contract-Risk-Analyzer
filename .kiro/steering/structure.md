# Project Structure

## Layout

```
├── mcp_server_project/              # Core MCP service + deployment infra
│   ├── mcp_server.py               # FastMCP server with business tools
│   ├── mcp_client.py               # Async test client (streamable HTTP)
│   ├── requirements.txt            # Python dependencies
│   ├── Dockerfile                  # Multi-stage amd64 production build
│   ├── k8s-deployment.yaml         # Full K8s manifests (NS, Deploy, SVC, HPA, SA)
│   ├── build_amd64.sh              # ECR build+push script
│   └── .bedrock_agentcore.yaml     # AgentCore runtime config
├── api_gateway/                     # REST API channel (API GW + Lambda)
│   ├── lambda_handler.py           # Accepts uploads, calls MCP, returns results
│   └── requirements.txt
├── email_ingestion/                 # Email channel (SES → S3 → Lambda)
│   ├── lambda_handler.py           # Extracts attachments, analyzes, replies
│   └── requirements.txt
├── web_ui/                          # Browser-based upload interface
│   ├── index.html                  # Single-page app (vanilla HTML/CSS/JS)
│   └── deploy.sh                   # S3 static hosting deployment
├── agent_hosting/                   # Example agents (numbered, self-contained)
│   ├── 01-strands-with-bedrock-model/
│   ├── 02-langgraph-with-bedrock-model/
│   ├── 03-crewai-with-bedrock-model/
│   └── 04-strands-with-openai-model/
├── gateway_config.yaml              # CloudFormation template for gateway
├── eks_cluster.yaml                 # CloudFormation template for EKS cluster
├── dynamodb_table.yaml              # CloudFormation template for DynamoDB + export bucket
├── api_and_email_stack.yaml         # CloudFormation template for API + email pipeline
├── email_ingestion_stack.yaml       # CloudFormation template for SES email ingestion (OPTIONAL)
├── rest_api_stack.yaml              # CloudFormation template for REST API channel (OPTIONAL)
├── deploy_all.sh                    # One-command full deployment
├── teardown.sh                      # One-command full cleanup
├── GATEWAY_SETUP.md                 # Gateway deployment guide
├── EKS_SETUP_SUMMARY.md            # Infrastructure overview
├── QUICKSTART.sh                    # 5-step deployment reference
└── README.md
```

## Conventions

### Naming

- Agent examples: numbered prefix + kebab-case (`01-strands-with-bedrock-model`)
- Python files: `snake_case.py`
- Config files: dot-prefixed YAML (`.bedrock_agentcore.yaml`)
- Shell scripts: `snake_case.sh`
- K8s/CFN templates: `kebab-case.yaml`

### Agent Example Pattern

Each agent folder is self-contained with:
- Main agent script (entrypoint)
- Local development variant (`local_*.py`)
- `requirements.txt`
- `.bedrock_agentcore.yaml` config
- Optional: `Dockerfile`, `images/` folder, invoke/config scripts

### MCP Tool Pattern

Tools in `mcp_server.py` follow this structure:
- Decorated with `@mcp.tool()`
- Pure functions with type hints and docstrings
- Input validation within the function body
- Stateless and idempotent

### Agent Entrypoint Pattern

All agents follow:
```python
from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()

@app.entrypoint
def handler(payload):
    user_input = payload.get("prompt")
    # ... agent logic ...
    return response_string

if __name__ == "__main__":
    app.run()
```

### Kubernetes Namespace

All K8s resources deploy into the `bedrock-agentcore` namespace.

### Security Defaults

- Non-root containers (UID 1000)
- Read-only root filesystem
- All capabilities dropped
- Pod anti-affinity for HA
- IAM role-based auth (no API keys)
