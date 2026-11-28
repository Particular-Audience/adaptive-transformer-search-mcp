# Changelog

## 0.2.0

- Add demo mode (`ATS_MCP_DEMO=1`). The server starts without `CLIENT_ID`, `CLIENT_SHORTCODE`, and `CLIENT_SECRET`, registers the same `search`, `filtered_search`, and `sorted_search` tools and resources, and returns one canned result marked `demo`. Live mode still requires those three variables and exits with a clear error when any are missing.
- Select the transport with `MCP_TRANSPORT=stdio` or `MCP_TRANSPORT=sse`. The default is stdio. `HOST`, `PORT`, and `MESSAGE_PATH` are applied only for SSE.
- Publish the distribution as `particular-audience-ats-mcp` with a `particular-audience-ats-mcp` console script, so `uvx particular-audience-ats-mcp` works after a PyPI release.
- Run the container as a non-root user, default it to stdio, and build it without secrets.
- Add `glama.json` so the Glama listing can be claimed, and a tag workflow that pushes `ghcr.io/particular-audience/adaptive-transformer-search-mcp` and publishes to PyPI with trusted publishing.
- Drop unused dependencies (`fastembed`, `mcp-use`, `gql`, `requests-toolbelt`). `fastembed` pulled a large ONNX runtime that the server never imported.
- Pass the startup auth check into the FastMCP constructor. It was previously assigned after FastMCP had already copied its lifespan, so the check never ran. Demo mode skips it. A failed live check is logged and does not stop the process.
- Add `check_price_beat` as a thin relay of DiscoveryOS's approved offer: list price, offer price, discount, currency when present, product URL, backend SKU when present, and expiry when present. An explicit no-offer assigns nothing. A capped or self-discount remains available when it does not beat a competitor. The server does not infer beat, match, or affirm, and it does not enforce competitor, SKU, or basket policy.
- Add `issue_price_beat_coupon`, off unless `PRICE_BEAT_ENABLE_COUPONS` is on. Live retrieval also requires header or bearer auth. It returns the preloaded code from the PA coupon service for an approved offer and does not invent one. The code is submitted, not applied. Co-funding is not calculated here.

## 0.1.0

- Initial MCP server for Particular Audience Adaptive Transformer Search.
