# Multi-stage build for amd64 architecture
# Build on macOS (ARM) but target Linux amd64 for EKS deployment
# Note: --platform flag required for cross-compilation from macOS → Linux amd64

FROM --platform=linux/amd64 python:3.11-slim-bookworm as builder

WORKDIR /app

# Install build dependencies for amd64
# Pin versions for reproducibility
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential=12.9 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install dependencies to a shared location
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# Production image for amd64
# Note: --platform flag required for cross-compilation from macOS → Linux amd64
FROM --platform=linux/amd64 python:3.11-slim-bookworm

WORKDIR /app

# Copy Python dependencies from builder to system site-packages
COPY --from=builder /install /usr/local

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AWS_REGION=eu-north-1 \
    AWS_DEFAULT_REGION=eu-north-1

# Create non-root user
RUN useradd -m -u 1000 bedrock_agentcore

# Copy application code
COPY mcp_server.py .
COPY mcp_client.py .

# Change ownership to non-root user
RUN chown -R bedrock_agentcore:bedrock_agentcore /app

USER bedrock_agentcore

# Expose port
EXPOSE 8000

# Run the MCP server
CMD ["python", "mcp_server.py"]
