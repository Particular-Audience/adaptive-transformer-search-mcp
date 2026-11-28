# Particular Audience Adaptive Transformer Search MCP server.
# The image builds with no secrets and runs as a non-root user.
# Default transport is stdio (stdout is the MCP protocol stream).
#
# Demo, no credentials:
#   docker run -i --rm -e ATS_MCP_DEMO=1 particular-audience-ats-mcp
# Live:
#   docker run -i --rm --env-file .env particular-audience-ats-mcp
# SSE (HOST, PORT, and MESSAGE_PATH apply only to this transport):
#   docker run --rm -p 3000:3000 -e MCP_TRANSPORT=sse -e ATS_MCP_DEMO=1 particular-audience-ats-mcp

FROM python:3.11-slim

LABEL org.opencontainers.image.source="https://github.com/particular-audience/adaptive-transformer-search-mcp" \
      org.opencontainers.image.description="Particular Audience Adaptive Transformer Search MCP server" \
      org.opencontainers.image.licenses="MIT"

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin mcp

WORKDIR /app

COPY pyproject.toml README.md LICENSE mcp_search_server.py price_beat.py ./

RUN pip install --no-cache-dir .

USER mcp

ENV MCP_TRANSPORT=stdio \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["particular-audience-ats-mcp"]
