# Changelog

## 0.2.0

- Add demo mode (`ATS_MCP_DEMO=1`). The server starts without `CLIENT_ID`, `CLIENT_SHORTCODE`, and `CLIENT_SECRET`, registers the same `search`, `filtered_search`, and `sorted_search` tools and resources, and returns an illustrative catalogue marked `demo`. Live mode still requires those three variables and exits with a clear error when any are missing.
- Select the transport with `MCP_TRANSPORT=stdio` or `MCP_TRANSPORT=sse`. The default is stdio. `HOST`, `PORT`, and `MESSAGE_PATH` are applied only for SSE.
- Publish the distribution as `particular-audience-ats-mcp` with a `particular-audience-ats-mcp` console script, so `uvx particular-audience-ats-mcp` works after a PyPI release.
- Run the container as a non-root user, default it to stdio, and build it without secrets.
- Add `glama.json` so the Glama listing can be claimed, and a tag workflow that pushes `ghcr.io/particular-audience/adaptive-transformer-search-mcp` and publishes to PyPI with trusted publishing.
- Drop unused dependencies (`fastembed`, `mcp-use`, `gql`, `requests-toolbelt`). `fastembed` pulled a large ONNX runtime that the server never imported.
- Pass the startup auth check into the FastMCP constructor. It was previously assigned after FastMCP had already copied its lifespan, so the check never ran. Demo mode skips it. A failed live check is logged and does not stop the process.
- Demo search returns several illustrative `example.com` products that chain by id into `check_price_beat`, including a self-discount of 100 to 95. Demo coupons are fake `DEMO-PB-XXXX` codes, non-redeemable, with a 30-minute validity labelled as a demo value. Optional `currency` and `locale` reprice that example; the default is USD and the label is illustrative. Live responses are passed through.
- Tool descriptions state when to call each tool, what to pass, what to tell the user, and that checkout submits a code via ACP or UCP `discounts.codes` or the retailer site. `no_offer` and errors tell the agent not to invent a discount.
- Add `MCP_TRANSPORT=streamable-http` beside stdio and SSE. HTTP binds to `127.0.0.1` unless `HOST` is set. `MCP_INBOUND_BEARER_TOKEN` optionally requires a bearer token on SSE and streamable HTTP.
- Add `server.json` for the official MCP registry and `smithery.yaml` for a stdio Smithery start. They are not submitted by this repository.
- Add `check_price_beat` as a relay of the documented Price Beat response (`price`, `bestPrice`, `discountedPrice`) with `offer_state` `approved` or `no_offer`. The server does not infer beat, match, or affirm, does not compare prices, and does not calculate a discount. `issue_price_beat_coupon` sends `d` only when the backend included a discount amount.
- Add `issue_price_beat_coupon`, off unless `PRICE_BEAT_ENABLE_COUPONS` is on. It returns the documented coupon `payload` when `code` is 0. The code is submitted, not applied. Search reads the documented `payload.result` list.

## 0.1.0

- Initial MCP server for Particular Audience Adaptive Transformer Search.
