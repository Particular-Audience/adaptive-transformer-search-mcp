# Builds with no secrets. Default process is stdio.
# Demo:  docker run --rm -i -e ATS_MCP_DEMO=1 <image>
# Live:   docker run --rm -i --env-file .env <image>
FROM python:3.11-slim

RUN pip install --no-cache-dir "uv==0.13.10"

WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE mcp_search_server.py ./

RUN uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt \
    && uv pip install --system --break-system-packages --no-cache -r /tmp/requirements.txt \
    && uv pip install --system --break-system-packages --no-cache --no-deps . \
    && rm -rf /tmp/requirements.txt /root/.cache

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin mcp \
    && chown -R mcp:mcp /app

USER mcp

ENV MCP_TRANSPORT=stdio \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

LABEL org.opencontainers.image.source="https://github.com/Particular-Audience/adaptive-transformer-search-MCP" \
      org.opencontainers.image.description="Particular Audience Adaptive Transformer Search MCP server" \
      org.opencontainers.image.licenses="MIT"

# Documented for MCP_TRANSPORT=sse. The default stdio process does not listen.
EXPOSE 3000

ENTRYPOINT ["particular-audience-ats-mcp"]
