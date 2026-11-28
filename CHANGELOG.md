# Changelog

## 0.2.0

- Add root `glama.json` so the organization listing can be claimed on Glama (`imonhoque`).
- Add demo mode (`ATS_MCP_DEMO=1`). The server starts without `CLIENT_ID`, `CLIENT_SHORTCODE`, or `CLIENT_SECRET`, registers the same tools and resources, and returns a small canned catalog marked `DEMO`. Live mode still requires those three variables and fails at import with a `ValueError` when any are missing.
- Select the transport with `MCP_TRANSPORT=stdio|sse` (default `stdio`). `HOST`, `PORT`, and `MESSAGE_PATH` are read only for SSE.
- Publish the distribution as `particular-audience-ats-mcp` with a `particular-audience-ats-mcp` console script so `uvx particular-audience-ats-mcp` works after a PyPI release.
- Run the container as non-root uid 10001. The image build does not need secrets and defaults to stdio.
- Drop unused dependencies `fastembed`, `mcp-use`, `gql`, and `requests-toolbelt`.
- Add a tag workflow that pushes `ghcr.io/particular-audience/adaptive-transformer-search-mcp` and publishes to PyPI with trusted publishing. No tokens are stored in the repo.

## 0.1.0

- Initial MCP server for Particular Audience Adaptive Transformer Search (`search`, `filtered_search`, `sorted_search`).
