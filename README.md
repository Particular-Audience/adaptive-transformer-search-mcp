# Adaptive Transformer Search MCP Server

This MCP (Model Context Protocol) server provides access to [Particular Audience's Adaptive Transformer Search (ATS)](https://particularaudience.com/search/) - an AI-powered eCommerce search solution that harnesses the power of Large Language Models to understand customer search intent and eliminate zero search results.

## What is Adaptive Transformer Search?

Adaptive Transformer Search (ATS) represents a revolutionary leap beyond traditional keyword-based search and basic catalog browsing. Unlike conventional search that relies on exact token matching, ATS uses the same transformer technology behind OpenAI's GPT and Google's translation systems to understand the semantic meaning and intent behind customer queries. This enables the system to understand the difference between "chocolate milk" and "milk chocolate," handle natural language queries, and provide relevant results even when exact keyword matches don't exist.

### Benefits Over Traditional Search

ATS addresses the $300 billion search problem in eCommerce by eliminating the need for manual synonym rules, redirects, and ongoing search maintenance. Traditional keyword search requires extensive manual configuration and often fails when customers use natural language or misspellings. ATS automatically understands customer intent, reducing zero search results by up to 70% while increasing search revenue by 20% and eliminating 99% of manual search management work.

### Merchandising Control for Retailers

One of the key advantages of ATS is the ability for retailers to maintain merchandising control over how LLMs interpret and rank search results. Retailers can boost specific products, brands, or categories within search results based on promotional campaigns, inventory levels, or margin objectives. This ensures that while the AI provides intelligent, relevant results, retailers retain the ability to influence discovery in alignment with their business goals.

### Enabling Retail Media in LLM Discovery

ATS seamlessly integrates retail media capabilities into the search experience, allowing sponsored products to be intelligently woven into search results. This creates new revenue opportunities for retailers while maintaining relevance and user experience. The system can prioritize sponsored products when they genuinely match customer intent, creating a win-win scenario for retailers, advertisers, and customers.

## Features

This MCP server provides three main search tools that interface with the Particular Audience Search API, giving you access to all ATS capabilities:

- **Search**: Adaptive Transformer Search with natural language understanding, optional filters, and pagination
- **Filtered Search**: ATS search with required filters to narrow results while maintaining semantic understanding
- **Sorted Search**: ATS search with custom sorting options (price, popularity, etc.) and merchandising control

The server handles authentication automatically and provides comprehensive error handling and retry logic. All searches benefit from ATS's transformer technology, eliminating zero search results and providing intelligent, relevant product matches.

## ATS Capabilities Available Through This MCP Server

When you use this MCP server, you get access to all Adaptive Transformer Search capabilities:

### Natural Language Understanding
- Understands semantic meaning behind queries (e.g., "chocolate milk" vs "milk chocolate")
- Handles natural language queries like "comfortable shoes for walking under $100"
- Processes misspellings and variations automatically

### Intelligent Search Results
- Eliminates zero search results by up to 70%
- Provides relevant results even when exact keyword matches don't exist
- Understands product relationships and context

### Merchandising Control
- Boost specific products, brands, or categories in search results
- Control ranking based on promotional campaigns, inventory, or margin objectives
- Maintain business control while leveraging AI intelligence

### Retail Media Integration
- Seamlessly integrate sponsored products into search results
- Maintain relevance while creating revenue opportunities
- Intelligent placement of retail media content

### Zero Manual Maintenance
- No need for synonym rules, redirects, or manual search configuration
- Automatically adapts to changes in user behavior and catalog data
- Reduces manual search management work by 99%

## Connecting to Onsite LLM/Chat Agents

This MCP server enables seamless integration of ATS into your existing LLM-powered chat agents and discovery experiences. By connecting this server to your onsite AI assistant, customers can now search your product catalog using natural language through chat interfaces. The AI can understand complex queries like "show me comfortable shoes for walking that are under $100" and return relevant results, even if the customer doesn't use exact product names or categories. This creates a more intuitive, conversational shopping experience that feels natural to customers while driving higher conversion rates.

## Install

This server is a Python package named `particular-audience-ats-mcp`. Install it with [uv](https://docs.astral.sh/uv/). `uvx` runs the console script without a clone. This is Python, so `npx` does not apply.

Python 3.11 or newer is required. The default transport is stdio: the process speaks MCP on stdin and stdout, and logs go to stderr.

### Demo

No credentials. Search tools return one canned product marked `demo` and do not call the Particular Audience API.

```bash
ATS_MCP_DEMO=1 uvx particular-audience-ats-mcp
```

From a checkout of this repository, before the package is on PyPI:

```bash
ATS_MCP_DEMO=1 uv run particular-audience-ats-mcp
```

### Live

`uvx` works once version 0.2.0 or newer is on PyPI. Live mode is the default, with `ATS_MCP_DEMO` unset. The process exits with an error if `CLIENT_ID`, `CLIENT_SHORTCODE`, or `CLIENT_SECRET` is missing.

```bash
CLIENT_ID="your_client_id" CLIENT_SHORTCODE="your_client_shortcode" CLIENT_SECRET="your_client_secret" AUTH_ENDPOINT="https://your-auth-endpoint.example.com" SEARCH_API_ENDPOINT="https://your-search-api.example.com" uvx particular-audience-ats-mcp
```

### Docker

The image runs as uid 10001, builds with no secrets, and defaults to stdio. Pass `-i` so the client can write to the server's stdin. After the `v0.2.0` image is published:

```bash
docker run -i --rm -e ATS_MCP_DEMO=1 ghcr.io/particular-audience/adaptive-transformer-search-mcp:0.2.0
```

From this repository:

```bash
docker build -t particular-audience-ats-mcp . && docker run -i --rm -e ATS_MCP_DEMO=1 particular-audience-ats-mcp
```

Live container, stdio:

```bash
docker run -i --rm --env-file .env ghcr.io/particular-audience/adaptive-transformer-search-mcp:0.2.0
```

SSE is optional. `HOST`, `PORT`, and `MESSAGE_PATH` are read only when `MCP_TRANSPORT=sse`.

```bash
docker run --rm -p 3000:3000 -e MCP_TRANSPORT=sse -e ATS_MCP_DEMO=1 -e PORT=3000 ghcr.io/particular-audience/adaptive-transformer-search-mcp:0.2.0
```

A stdio Docker client entry (Claude Desktop, Cursor, or any client that uses `mcpServers`):

```json
{
  "mcpServers": {
    "adaptive-transformer-search": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-e", "MCP_TRANSPORT",
        "-e", "CLIENT_ID",
        "-e", "CLIENT_SHORTCODE",
        "-e", "CLIENT_SECRET",
        "-e", "AUTH_ENDPOINT",
        "-e", "SEARCH_API_ENDPOINT",
        "ghcr.io/particular-audience/adaptive-transformer-search-mcp:0.2.0"
      ],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com"
      }
    }
  }
}
```

### Claude Desktop

Config file:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "adaptive-transformer-search": {
      "command": "uvx",
      "args": ["particular-audience-ats-mcp"],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com"
      }
    }
  }
}
```

For a demo with no credentials, set `"ATS_MCP_DEMO": "1"` and omit the five live variables. Quit and relaunch Claude Desktop after saving. Logs: `~/Library/Logs/Claude/mcp-server-adaptive-transformer-search.log`.

### Cursor

`~/.cursor/mcp.json` (or `.cursor/mcp.json` in a project):

```json
{
  "mcpServers": {
    "adaptive-transformer-search": {
      "command": "uvx",
      "args": ["particular-audience-ats-mcp"],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com"
      }
    }
  }
}
```

### VS Code

`.vscode/mcp.json`:

```json
{
  "servers": {
    "adaptive-transformer-search": {
      "type": "stdio",
      "command": "uvx",
      "args": ["particular-audience-ats-mcp"],
      "env": {
        "MCP_TRANSPORT": "stdio",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com"
      }
    }
  }
}
```

### Environment variables

| Variable | When | Default | Purpose |
| --- | --- | --- | --- |
| `ATS_MCP_DEMO` | optional | unset | `1`, `true`, `yes`, or `on` starts without credentials and returns canned results marked demo. Any other value is live mode. |
| `MCP_TRANSPORT` | optional | `stdio` | `stdio` or `sse`. |
| `CLIENT_ID` | live | | Particular Audience client / website id. |
| `CLIENT_SHORTCODE` | live | | Client shortcode sent with each search. |
| `CLIENT_SECRET` | live | | Client secret for the token request. |
| `AUTH_ENDPOINT` | live search | | Token endpoint. |
| `SEARCH_API_ENDPOINT` | live search | | Search endpoint. |
| `HOST` | SSE only | `0.0.0.0` | Bind address. |
| `PORT` | SSE only | `3000` | Bind port. |
| `MESSAGE_PATH` | SSE only | `/mcp/messages/` | Path for SSE POST messages. |
| `ENABLE_PRICE_BEAT` | optional | off | Register `check_price_beat` when the Price Beat endpoint, retailer, and selected auth are set. |
| `PRICE_BEAT_API_ENDPOINT` | live Price Beat | | Origin for `/price-beat` and `/b2b/coupon`. |
| `PRICE_BEAT_RETAILER` | live Price Beat | | `retailer` / coupon `client` value. Not read from `CLIENT_SHORTCODE`. |
| `PRICE_BEAT_AUTH` | optional | `none` | `none` (public query-string contract), `headers` (`x-client-id` and `x-client-secret`), or `bearer` (a token you supply). |
| `PRICE_BEAT_CLIENT_ID` | `headers` auth | | Price Beat client id. Not `CLIENT_ID`. |
| `PRICE_BEAT_CLIENT_SECRET` | `headers` auth | | Price Beat client secret. Not `CLIENT_SECRET`. |
| `PRICE_BEAT_BEARER_TOKEN` | `bearer` auth | | Pre-issued token. This server does not mint one. |
| `PRICE_BEAT_MODE` | optional | `standard` | `affirm_only` suppresses every discount, including a self-discount. |
| `PRICE_BEAT_ENABLE_COUPONS` | optional | off | Register `issue_price_beat_coupon`. Financial write. Live use also needs `headers` or `bearer` auth. |

A `.env` file in the working directory is loaded when present. See `env.sample`.

## Price Beat

This server is a thin adapter. DiscoveryOS approves the offer, including which competitors count, self-discounts, and SKU or basket caps. `check_price_beat` relays that result. It does not decide beat, match, or affirm from the prices, and it does not apply those caps itself.

The public Price Beat call is `GET /price-beat?retailer=&url=`. The published sample is `{"price": 1795, "bestPrice": 1616, "discountedPrice": 1615}` with no currency field. `price` is the list price and `discountedPrice` is the offer price. `bestPrice` is competitor metadata only. A lower offer stays available when it does not beat or match `bestPrice`. An explicit no-offer, including a non-200 response, an HTTP 200 error body, a negative amount, or a list price that does not match `current_price`, produces no coupon.

The public coupon call is `GET /b2b/coupon?d=&client=&c=`. The published success sample is `{"code": 0, "payload": "COUPON_CODE", "type": 1}`. `payload` is the code. `code` is the status. Those pages do not show auth headers. `PRICE_BEAT_AUTH=headers` sends `x-client-id` and `x-client-secret`, and `PRICE_BEAT_AUTH=bearer` sends a token you already have. This server does not mint an `api:pbg` JWT. Search credentials are never sent. Live coupon retrieval stays off unless `PRICE_BEAT_ENABLE_COUPONS=1` and auth is `headers` or `bearer`.

### How a code reaches checkout

1. Particular Audience provisions Price Beat codes into the retailer's promo engine, through the retailer's coupon API or a bulk upload of pre-generated codes. The retailer already recognises those codes. This MCP server does not upload the batch and does not create the promo rule.
2. `check_price_beat` returns `offer_state` `approved` or `no_offer`, with list price, offer price, discount, currency when the response includes it, scope `product_url`, backend SKU when the response includes it, and expiry when the response includes a timestamp.
3. `issue_price_beat_coupon` calls the existing coupon service and returns that preloaded code for the approved offer. It does not invent a code. A no-offer result retrieves nothing. A capped discount that does not beat a competitor still can. `customer_id` is sent as `c`. The discount from the approved offer is sent as `d`, in the same unconfirmed units as the price-beat numbers. The published sample's difference is `1795 - 1615 = 180`.
4. The agent submits the code as `discounts.codes` on an [ACP](https://www.agenticcommerce.dev/docs/concepts/extensions) or [UCP](https://ucp.dev/2026-08-25/specification/shopping/extensions/discount/) checkout, or in the retailer's own checkout. That submission is not the applied discount. The retailer applies it and confirms the result in `discounts.applied` or its promo engine. The agent does not redeem the code.

`PRICE_BEAT_MODE=affirm_only` suppresses every discount the API returns, including a self-discount, and retrieves no code. There is no mark-as-used call. Repeat coupon calls are sent to the coupon service again. Whether that service returns the same assignment is not confirmed, so this server does not add its own retry or idempotency cache.

Co-funding is out of scope here. Contributions are calculated later from confirmed redemptions at the agreed percentage. Issuing or submitting a code does not settle a contribution.

Demo mode (`ATS_MCP_DEMO=1`) registers `check_price_beat` with three simulated products and does not call the network. The amounts below are synthetic. The coupon tool stays off, and demo mode does not return a code.

| URL | Backend SKU | Simulated result |
| --- | --- | --- |
| `https://demo.example/products/beat-sku` | `DEMO-BEAT` | Approved. List 119.00, competitor 112.00, offer 111.90 AUD. |
| `https://demo.example/products/capped-sku` | `DEMO-CAPPED` | Approved cap that does not beat the competitor. List 100, competitor 80, offer 90 AUD. |
| `https://demo.example/products/no-offer-sku` | `DEMO-NO-OFFER` | Explicit no-offer. No coupon. |

### Glama

The listing is [Adaptive Transformer Search on Glama](https://glama.ai/mcp/servers/Particular-Audience/adaptive-transformer-search-mcp). `glama.json` names the GitHub maintainer who can claim it (`imonhoque`).

Glama builds the server and runs `initialize`, `tools/list`, `resources/list`, and `prompts/list` with no real secrets. Set `ATS_MCP_DEMO=1` in the [Dockerfile admin](https://glama.ai/mcp/servers/Particular-Audience/adaptive-transformer-search-mcp/admin/dockerfile) environment so that check can start the process. Keep `MCP_TRANSPORT` at `stdio` (the default). Do not put live credentials in the build. After the build test passes, use Make Release on Glama. That release is separate from the git tag below.

If the admin form asks for build steps instead of this repository's Dockerfile, use `pip install .` and command `particular-audience-ats-mcp`, with `ATS_MCP_DEMO=1`.

### Releasing

Publishing is manual. Nothing in this repo is published by a pull request. On a tag named `v` plus the `pyproject.toml` version (for this release, `v0.2.0`), `.github/workflows/release.yml` does two things, both without committed secrets:

- Pushes `ghcr.io/particular-audience/adaptive-transformer-search-mcp:<version>` and `:latest` using `GITHUB_TOKEN`.
- Builds the sdist and wheel with `uv build` and uploads them to PyPI with [trusted publishing](https://docs.pypi.org/trusted-publishers/) (OIDC). The PyPI project name is `particular-audience-ats-mcp`.

Repo settings required before the first tag:

1. GitHub → Settings → Environments → create an environment named `pypi`. Do not add secrets. The release job's `environment: pypi` must match the PyPI publisher.
2. PyPI → Account settings → Publishing → add a pending publisher for a project that does not exist yet:
   - PyPI project name: `particular-audience-ats-mcp`
   - Owner: `particular-audience`
   - Repository name: `adaptive-transformer-search-mcp`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. GitHub Actions must be allowed to create packages. If the organization sets workflow permissions to read-only, switch this repository (Settings → Actions → General → Workflow permissions) to read and write, so the job's `packages: write` grant is honored. No personal access token is stored in the repo.
4. After the first image push, open the `adaptive-transformer-search-mcp` package on ghcr.io and set the visibility to public if `docker pull` should work without a login.

Then push the tag `v0.2.0`. The workflow rejects a tag that does not match `project.version`.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details. 