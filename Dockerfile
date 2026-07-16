# Multi-stage build for Meta MCP Server
FROM python:3.11-slim as builder

# Install UV package manager
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Set working directory
WORKDIR /app

# Copy project files
COPY pyproject.toml uv.lock ./
COPY src/ ./src/
COPY README.md ./

# Install dependencies and build
RUN uv sync --frozen --no-dev

# Production stage
FROM python:3.11-slim

# Install runtime dependencies
RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy UV and virtual environment from builder
COPY --from=builder /bin/uv /bin/uv
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src /app/src

# Ship the config presets (config/docker.yaml is used by the default command)
COPY config/ /app/config/

# Set working directory
WORKDIR /app

# Create non-root user
RUN useradd --create-home --shell /bin/bash metauser
RUN chown -R metauser:metauser /app
USER metauser

# Set environment variables
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/src"

# Create runtime directories
RUN mkdir -p /app/logs /app/data

# Health check: the Gradio dashboard serves the root path (there is no /health).
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8080/ || exit 1

# Expose the web UI port (the north-bound MCP interface is stdio, not a port)
EXPOSE 8080

# Default command: start the dashboard + router. Qdrant is provided by
# docker-compose, so skip auto-setup; docker.yaml binds the UI to 0.0.0.0
# and points the vector store at the `qdrant` service.
CMD ["meta-mcp", "start", "--no-setup", "--config", "/app/config/docker.yaml"]
