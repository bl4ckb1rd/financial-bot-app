# ==============================================================================
# Stage 1: Build Vue 3 Frontend Single-Page Application (SPA)
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /app/frontend

# Install dependencies using package-lock.json for deterministic builds
COPY frontend/package*.json ./
RUN npm ci

# Copy frontend source and build production distribution
COPY frontend/ ./
RUN npm run build

# ==============================================================================
# Stage 2: Final Runtime Image (Python 3.12 Slim)
# ==============================================================================
FROM python:3.12-slim AS runner

# Optimize Python execution in containers
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH="/app/src:${PYTHONPATH}" \
    BOT_DB_PATH="/app/data/bot.db" \
    BOT_AUDIT_LOG_PATH="/app/logs/audit.jsonl"

WORKDIR /app

# Install runtime utilities (curl for healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install uv from official binary image for fast, reliable package management
COPY --from=ghcr.io/astral-sh/uv:0.6.5 /uv /uvx /bin/

# Copy dependency specifications first to leverage Docker layer caching
COPY pyproject.toml README.md ./

# Install project dependencies
RUN uv pip install --system --no-cache -r pyproject.toml

# Create non-root user and persistent directories
RUN useradd -m -u 1000 botuser && \
    mkdir -p /app/data /app/logs /app/frontend/dist && \
    chown -R botuser:botuser /app

# Copy application source code
COPY --chown=botuser:botuser src/ /app/src/

# Copy compiled frontend SPA from builder stage
COPY --from=frontend-builder --chown=botuser:botuser /app/frontend/dist /app/frontend/dist

# Switch to non-root user for security
USER botuser

# Persistent volumes for state database and audit logs
VOLUME ["/app/data", "/app/logs"]

# Expose API and Web Dashboard port
EXPOSE 8000

# Container health check endpoint
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/bot/status || exit 1

# Start FastAPI application with uvicorn
CMD ["uvicorn", "financial_bot.main:app", "--host", "0.0.0.0", "--port", "8000"]
