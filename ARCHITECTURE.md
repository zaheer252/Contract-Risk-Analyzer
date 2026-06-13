# Architecture Diagram

## Complete System Architecture

```mermaid
graph TB
    %% ============================================================
    %% DOCUMENT SUBMISSION CHANNELS (Top Layer)
    %% ============================================================
    subgraph Channels["📥 Document Submission Channels"]
        direction LR
        WebUI["🌐 Web UI<br/>(S3 Static Site)<br/>Drag & Drop Upload"]
        RestAPI["🔌 REST API<br/>(API Gateway + Lambda)<br/>Programmatic Access"]
        Email["📧 Email Ingestion<br/>(SES → S3 → Lambda)<br/>contracts@cloudageglobal.com"]
    end

    %% ============================================================
    %% AGENT LAYER
    %% ============================================================
    subgraph Agents["🤖 Agent Layer (Bedrock AgentCore)"]
        direction LR
        Strands["Strands Agent<br/>(Bedrock Nova Pro)"]
        LangGraph["LangGraph Agent<br/>(Bedrock Nova Pro)"]
        CrewAI["CrewAI Agent<br/>(Bedrock Multi-Agent)"]
        StrandsOAI["Strands Agent<br/>(OpenAI)"]
    end

    %% ============================================================
    %% GATEWAY LAYER
    %% ============================================================
    subgraph Gateway["🔒 Gateway Layer (CloudFormation)"]
        GW["Bedrock AgentCore Gateway<br/>• IAM Role Authentication<br/>• CloudWatch Logging<br/>• MCP Endpoint Routing"]
    end

    %% ============================================================
    %% MCP TOOL LAYER (EKS)
    %% ============================================================
    subgraph EKS["⚙️ Tool Layer — MCP Server (Amazon EKS)"]
        subgraph K8s["Kubernetes (bedrock-agentcore namespace)"]
            direction LR
            Pod1["Pod 1<br/>mcp-server"]
            Pod2["Pod 2<br/>mcp-server"]
            PodN["Pod N<br/>(HPA: 2–10)"]
        end
        SVC["K8s Service<br/>(ClusterIP :8000)"]
        LB["AWS Load Balancer<br/>(ELB :8000/mcp)"]
    end

    %% ============================================================
    %% MCP TOOLS
    %% ============================================================
    subgraph Tools["🛠️ MCP Tools (FastMCP / Python 3.11)"]
        direction LR
        T1["parse_document<br/>PDF/DOCX/TXT → Text"]
        T2["summarize_text<br/>Business Summaries"]
        T3["analyze_contract_risk<br/>Rule-Based (~50ms)"]
        T4["deep_analyze_contract<br/>Hybrid: Rules + AI (~3-5s)"]
        T5["format_customer_response<br/>Professional Messages"]
    end

    %% ============================================================
    %% AWS SERVICES (Backend)
    %% ============================================================
    subgraph AWS["☁️ AWS Services"]
        direction LR
        Bedrock["Amazon Bedrock<br/>(Nova Pro v1:0<br/>eu-north-1)"]
        DynamoDB["DynamoDB<br/>(contract-risk-analyses)<br/>GSI: by-date, by-risk-level"]
        SES["Amazon SES<br/>(Email Send/Receive)"]
        Secrets["Secrets Manager<br/>(Cognito Creds)"]
        CW["CloudWatch<br/>(Logs + Metrics)"]
        ECR["Amazon ECR<br/>(legal-doc-analyzer)"]
        S3Emails["S3<br/>(Email Attachments)"]
        Cognito["Amazon Cognito<br/>(JWT Auth)"]
    end

    %% ============================================================
    %% CONNECTIONS
    %% ============================================================

    %% Channels → MCP/Agents
    WebUI -->|"HTTP POST<br/>base64 document"| LB
    RestAPI -->|"HTTP POST /analyze<br/>x-api-key auth"| LB
    Email -->|"Extract attachments<br/>→ MCP analyze"| LB

    %% Agents → Gateway → MCP
    Strands --> GW
    LangGraph --> GW
    CrewAI --> GW
    StrandsOAI --> GW
    GW -->|"HTTP POST /mcp<br/>IAM Auth"| SVC

    %% EKS Internal
    LB --> SVC
    SVC --> Pod1
    SVC --> Pod2
    SVC --> PodN

    %% MCP Server → Tools
    Pod1 --- Tools
    Pod2 --- Tools
    PodN --- Tools

    %% Tools → AWS Services
    T4 -->|"InvokeModel"| Bedrock
    T1 -->|"Store results"| DynamoDB
    T3 -->|"Store results"| DynamoDB
    T4 -->|"Store results"| DynamoDB

    %% Channels → AWS Services
    Email -->|"Receive email"| SES
    Email -->|"Store raw email"| S3Emails
    RestAPI -->|"Store analysis"| DynamoDB

    %% Auth
    GW -->|"Validate JWT"| Cognito
    GW -->|"Fetch credentials"| Secrets
```

## Layered Architecture (Simplified)

```mermaid
graph LR
    subgraph "Layer 1: Ingestion"
        A[Web UI]
        B[REST API]
        C[Email]
    end

    subgraph "Layer 2: Agents"
        E[Strands]
        F[LangGraph]
        G[CrewAI]
    end

    subgraph "Layer 3: Gateway"
        H[AgentCore Gateway<br/>IAM + Logging]
    end

    subgraph "Layer 4: Tools"
        I[MCP Server<br/>FastMCP on EKS]
    end

    subgraph "Layer 5: AI + Storage"
        J[Bedrock Nova Pro]
        K[DynamoDB]
    end

    A --> I
    B --> I
    C --> I
    E --> H
    F --> H
    G --> H
    H --> I
    I --> J
    I --> K
```

## Infrastructure Deployment (CloudFormation Stacks)

```mermaid
graph TD
    subgraph "Core Infrastructure (Required)"
        EKSStack["eks_cluster.yaml<br/>EKS Cluster + Node Groups"]
        GWStack["gateway_config.yaml<br/>AgentCore Gateway + IAM"]
        DDBStack["dynamodb_table.yaml<br/>DynamoDB Table + S3 Export"]
    end

    subgraph "Optional Channels"
        EmailStack["email_ingestion_stack.yaml<br/>SES + S3 + Lambda"]
        APIStack["rest_api_stack.yaml<br/>API GW + Lambda + API Key"]
        ComboStack["api_and_email_stack.yaml<br/>Combined API + Email"]
    end

    subgraph "Container Build"
        Docker["Dockerfile<br/>(Multi-stage amd64)"]
        Build["build_amd64.sh<br/>→ ECR Push"]
        K8s["k8s-deployment.yaml<br/>NS + Deploy + SVC + HPA"]
    end

    EKSStack --> K8s
    Build --> K8s
    Docker --> Build
    GWStack -->|"Routes to"| K8s
    DDBStack -->|"Used by"| K8s
    EmailStack -->|"Calls"| K8s
    APIStack -->|"Calls"| K8s
```

## Data Flow: Contract Analysis Pipeline

```mermaid
sequenceDiagram
    participant User
    participant Channel as Submission Channel<br/>(Web/API/Email)
    participant LB as Load Balancer
    participant MCP as MCP Server<br/>(FastMCP on EKS)
    participant Bedrock as Amazon Bedrock<br/>(Nova Pro)
    participant DDB as DynamoDB
    participant SES as Amazon SES

    User->>Channel: Submit contract<br/>(PDF/DOCX/TXT)
    Channel->>LB: HTTP POST /mcp<br/>(base64 content)
    LB->>MCP: Route to pod

    Note over MCP: Step 1: Parse Document
    MCP->>MCP: parse_document()<br/>Extract text from file

    Note over MCP: Step 2: Quick Risk Scan
    MCP->>MCP: analyze_contract_risk()<br/>Rule-based patterns (~50ms)

    Note over MCP: Step 3: Deep AI Analysis
    MCP->>Bedrock: InvokeModel (Nova Pro)<br/>Clause-by-clause analysis
    Bedrock-->>MCP: AI findings + severity

    Note over MCP: Step 4: Combine Scores
    MCP->>MCP: deep_analyze_contract()<br/>Rules (40%) + AI (60%)

    MCP->>DDB: Store analysis results<br/>(risk_score, findings, timestamp)
    MCP-->>Channel: Return JSON response<br/>(score, clauses, recommendations)

    alt Email Channel
        Channel->>SES: Send notification<br/>(risk summary email)
        SES-->>User: Email with risk report
    else Web UI / REST API
        Channel-->>User: Display results<br/>(color-coded risk card)
    end
```

## Security Architecture

```mermaid
graph TB
    subgraph "External Access"
        Internet["Internet"]
    end

    subgraph "Authentication Layer"
        APIKey["API Key<br/>(REST API)"]
        JWT["JWT / Cognito<br/>(AgentCore Runtime)"]
        IAM["IAM Roles<br/>(Gateway ↔ MCP)"]
    end

    subgraph "Network Security"
        CORS["CORS Restrictions"]
        RateLimit["Rate Limiting<br/>(30 req/min)"]
        TLS["TLS Enforcement<br/>(SES Inbound)"]
        VPC["VPC Isolation"]
    end

    subgraph "Container Security"
        NonRoot["Non-root User<br/>(UID 1000)"]
        ReadOnly["Read-only Filesystem"]
        NoCaps["All Capabilities Dropped"]
        AntiAffinity["Pod Anti-Affinity<br/>(HA across nodes)"]
    end

    subgraph "Data Security"
        SecretsM["Secrets Manager<br/>(Cognito credentials)"]
        Encrypted["DynamoDB Encryption<br/>(at rest)"]
        SandboxSES["SES Sandbox<br/>(verified recipients only)"]
    end

    Internet --> APIKey
    Internet --> JWT
    APIKey --> CORS
    CORS --> RateLimit
    RateLimit --> VPC
    VPC --> NonRoot
    NonRoot --> ReadOnly
    IAM --> VPC
    JWT --> IAM
```

## EKS Cluster Topology

```mermaid
graph TB
    subgraph "Amazon EKS Cluster (eu-north-1)"
        subgraph "bedrock-agentcore namespace"
            SA["ServiceAccount<br/>(IRSA for IAM)"]
            CM["ConfigMap<br/>(AWS_REGION, LOG_LEVEL)"]

            subgraph "Deployment (RollingUpdate)"
                P1["Pod 1<br/>mcp-server<br/>CPU: 100-500m<br/>Mem: 256-512Mi"]
                P2["Pod 2<br/>mcp-server<br/>CPU: 100-500m<br/>Mem: 256-512Mi"]
            end

            SVC2["Service<br/>(ClusterIP :8000)"]
            HPA["HPA<br/>Min: 2 / Max: 10<br/>CPU 70% / Mem 80%"]
        end

        ELB["Elastic Load Balancer<br/>:8000 → Service"]
    end

    subgraph "External"
        ECR2["ECR<br/>legal-doc-analyzer:latest<br/>(~150MB amd64 image)"]
        CW2["CloudWatch Logs"]
    end

    ECR2 -->|"Pull image"| P1
    ECR2 -->|"Pull image"| P2
    ELB --> SVC2
    SVC2 --> P1
    SVC2 --> P2
    HPA -->|"Scale"| P1
    HPA -->|"Scale"| P2
    P1 -->|"Logs"| CW2
    P2 -->|"Logs"| CW2
    SA --> P1
    SA --> P2
    CM --> P1
    CM --> P2
```

## Deployment Modes

```mermaid
graph LR
    subgraph "Mode 1: Local Dev"
        Dev["python mcp_server.py<br/>localhost:8000"]
        Client["python mcp_client.py<br/>Direct HTTP"]
        Client --> Dev
    end

    subgraph "Mode 2: EKS Production"
        Build["build_amd64.sh<br/>Docker buildx → ECR"]
        Deploy["kubectl apply<br/>k8s-deployment.yaml"]
        Pods["2-10 Pods<br/>Auto-scaling"]
        Build --> Deploy --> Pods
    end

    subgraph "Mode 3: Gateway-Connected"
        Agent["Bedrock Agent"]
        GW2["AgentCore Gateway<br/>(CloudFormation)"]
        MCP2["MCP Server (EKS)"]
        Agent --> GW2 --> MCP2
    end
```

---

## Key Metrics

| Component | Value |
|-----------|-------|
| AWS Region | eu-north-1 |
| Account | 715840489033 |
| AI Model | Nova Pro v1:0 (EU inference) |
| MCP Port | 8000 |
| Pod Replicas | 2–10 (auto-scaling) |
| Image Size | ~150 MB |
| Cold Start | ~500-1000ms |
| Rule Analysis | ~50ms |
| Deep Analysis | ~3-5s |
| DynamoDB Table | contract-risk-analyses |
| Rate Limit | 30 req/min per IP |

