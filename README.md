# Adaptive Transformer Search MCP Server

Agent-facing summary. This server searches a retailer's catalog with Particular Audience Adaptive Transformer Search, then checks DiscoveryOS Price Beat for that product. To the agent, Price Beat is an offer or no offer. Particular Audience decides eligibility in the DiscoveryOS backend. This server relays that result and, when asked, retrieves a preloaded coupon code. It does not invent a discount.

Call the tools in this order:

1. `search`, `filtered_search`, or `sorted_search` to find products.
2. `check_price_beat` with the product URL. In demo mode the product id or SKU also works.
3. `issue_price_beat_coupon` only when `offer_state` is `approved` and the user wants a code.
4. Checkout submits the code through ACP or UCP `discounts.codes`, or the retailer's own coupon field. The agent does not apply or redeem it.

If a tool returns `no_offer`, `issued: false`, or an error, tell the user there is no discount and stop. Do not make up a price or a code.

Demo mode (`ATS_MCP_DEMO=1`) needs no credentials. Search returns several illustrative products on `example.com`, each with an id, title, URL, price, and currency, and each id chains into `check_price_beat`. The canned outcomes are an approved offer, a capped offer, a self-discount of 100 to 95, and no offer. They are reported only as `approved` or `no_offer`, plus the relayed `reason`. The coupon tool returns a fake `DEMO-PB-XXXX` code marked simulation and non-redeemable, with a 30-minute validity labelled as a demo value. Pass optional `currency` (ISO 4217) and/or `locale` to price that same example in the user's currency. The default is USD. Every demo currency is illustrative. Live mode returns the backend payload as-is and does not convert currency.

Live calls follow the Particular Audience docs: [Price Beat](https://docs.particularaudience.com/Price%20Beat/API/price-beat), [coupon](https://docs.particularaudience.com/Price%20Beat/API/coupon), and Search.

## Install

This server is a Python package named `particular-audience-ats-mcp`. Install it with [uv](https://docs.astral.sh/uv/). `uvx` runs the console script without a clone. This is Python, so `npx` does not apply.

Python 3.11 or newer is required. The default transport is stdio: the process speaks MCP on stdin and stdout, and logs go to stderr.

### Demo

No credentials. Search returns the illustrative `example.com` catalogue. `check_price_beat` and `issue_price_beat_coupon` stay on the canned path and do not call the Particular Audience API.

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

SSE and streamable HTTP are optional. `HOST` defaults to `127.0.0.1`. Set `HOST=0.0.0.0` when a container should publish the port. `PORT` applies to both HTTP transports. `MESSAGE_PATH` is read only when `MCP_TRANSPORT=sse`. Streamable HTTP is served at `/mcp`. Set `MCP_INBOUND_BEARER_TOKEN` to require `Authorization: Bearer <token>` on SSE and streamable HTTP. Stdio ignores that variable. Leave it unset to allow unauthenticated HTTP, which is appropriate only on localhost.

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
| `MCP_TRANSPORT` | optional | `stdio` | `stdio`, `sse`, or `streamable-http`. |
| `CLIENT_ID` | live | | Particular Audience client / website id. |
| `CLIENT_SHORTCODE` | live | | Client shortcode sent with each search. |
| `CLIENT_SECRET` | live | | Client secret for the token request. |
| `AUTH_ENDPOINT` | live search | | Token endpoint. |
| `SEARCH_API_ENDPOINT` | live search | | Search endpoint. |
| `HOST` | HTTP only | `127.0.0.1` | Bind address for SSE and streamable HTTP. Use `0.0.0.0` to publish a container port. |
| `PORT` | HTTP only | `3000` | Bind port for SSE and streamable HTTP. |
| `MESSAGE_PATH` | SSE only | `/mcp/messages/` | Path for SSE POST messages. Streamable HTTP stays on `/mcp`. |
| `MCP_INBOUND_BEARER_TOKEN` | HTTP only | unset | When set, SSE and streamable HTTP require this bearer token. Stdio ignores it. |
| `ENABLE_PRICE_BEAT` | optional | off | Register `check_price_beat` when the Price Beat endpoint, retailer, and selected auth are set. |
| `PRICE_BEAT_API_ENDPOINT` | live Price Beat | | Origin for `/price-beat` and `/b2b/coupon`. |
| `PRICE_BEAT_RETAILER` | live Price Beat | | `retailer` / coupon `client` value. Not read from `CLIENT_SHORTCODE`. |
| `PRICE_BEAT_AUTH` | optional | `none` | `none` (public query-string contract), `headers` (`x-client-id` and `x-client-secret`), or `bearer` (a token you supply). |
| `PRICE_BEAT_CLIENT_ID` | `headers` auth | | Price Beat client id. Not `CLIENT_ID`. |
| `PRICE_BEAT_CLIENT_SECRET` | `headers` auth | | Price Beat client secret. Not `CLIENT_SECRET`. |
| `PRICE_BEAT_BEARER_TOKEN` | `bearer` auth | | Pre-issued token. This server does not mint one. |
| `PRICE_BEAT_ENABLE_COUPONS` | optional | off | Register `issue_price_beat_coupon`. Financial write. The documented coupon GET has no auth header. |

A `.env` file in the working directory is loaded when present. See `env.sample`.

## Price Beat

DiscoveryOS, not this server, applies the retailer's pricing rules. `check_price_beat` calls the documented Price Beat endpoint and returns either an approved offer or no offer. It does not choose competitors, calculate a new price, or change checkout. Implementation is scoped with each retailer. There is no public endpoint in this server that changes prices.

Documented request: `GET /price-beat?retailer=CLIENT_SHORTCODE&url=PRODUCT_PAGE_URL`.

Documented response:

```json
{"price": 1795, "bestPrice": 1616, "discountedPrice": 1615}
```

`price` is the recorded feed price. `bestPrice` is the cheapest competitor price. `discountedPrice` is the price from the business rules. The tool uses those names and does not compare them. `offer_state` is `approved` when `price` and `discountedPrice` are present and numeric, including when the offer price is equal to or above the list price. `no_offer` is a validation failure: the response is missing, not an object, an amount is negative or not a number, an expiry value is not a timestamp, or the caller sku does not match a sku the backend sent. A `discount` field on the body is relayed as `discount_amount`. This server does not calculate one from the two prices.

Documented coupon request, which the widget uses for the required discount amount: `GET /b2b/coupon?d=DISCOUNT&client=CLIENT_SHORTCODE&c=CUSTOMER_ID`. The page heading also names the endpoint `/coupon`. This server calls the path in the fetch example, `/b2b/coupon`.

Documented success response:

```json
{"code": 0, "payload": "COUPON_CODE", "type": 1}
```

`code` is the status. `payload` is the preloaded coupon string. PA stores those coupons, from the retailer's coupon API or a bulk upload, and returns one for the widget to place in the site's coupon field. `issue_price_beat_coupon` does the same retrieval and does not invent a code. It is off unless `PRICE_BEAT_ENABLE_COUPONS` is set. The result is submitted, not applied: the retailer checkout validates the code, applies the discount and records the redemption. On an agent-assisted checkout that is ACP `discounts.codes` for ChatGPT or UCP `discounts.codes` for Google. The same code can go through the retailer's own site or app. MCP is one route; other APIs can carry the same decision.

The published samples include no auth header. Search calls are different: they use `Authorization: Bearer` from `POST /connect/token` with `grant_type=client_credentials`, and `POST /v1.4/search` with `website_id`, `q`, `client`, `start` and `size`. The search body field `result` is the product list. This server sends `CLIENT_ID` as `website_id` and `CLIENT_SHORTCODE` as `client`.

After a completed purchase, the [purchase event](https://docs.particularaudience.com/events/event-purchases) can include `priceBeatPromotions` and, unless the PA JavaScript tag is on the confirmation page, the retailer calls `GET https://extension.api.similarinc.com/b2b/coupon/mark_as_used?code=CODE&client=CLIENT_ID`. This server does not make that call. It belongs to the purchase confirmation step.

The coupon page describes `d` as the discount to apply, with an example of $10 plus $20 requested as $30, while the only numeric request sample is `d=180`, which equals `1795 - 1615`. This server does not subtract those prices. It sends `d` only when the Price Beat body included a discount amount, and it does not rescale it. Currency is not in the price-beat sample. The product feed stores a competitor amount discount in the smallest currency unit, and describes a self-discount amount as a currency value. Those statements are not the same, so unit conversion stays out of this server.

Trade Media co-funding is calculated after confirmed redemptions at the agreed percentage and settled retrospectively. This server does not calculate it.

Demo mode (`ATS_MCP_DEMO=1`) registers `check_price_beat` and `issue_price_beat_coupon` and does not call the network. Search returns the same products. Currency defaults to USD and is illustrative in every currency you pass. The coupon tool returns `DEMO-PB-XXXX`, `simulation: true`, `code_redeemable: false`, and `validity_window: "30 minutes"` with a note that the window is a demo value.

| Id | URL | What the simulated response shows |
| --- | --- | --- |
| `DEMO-SELF` | `https://example.com/products/self-discount` | Approved self-discount. `price` 100, no `bestPrice`, `discountedPrice` 95. Coupon `DEMO-PB-SLF1`. |
| `DEMO-BEAT` | `https://example.com/products/beat-sku` | Approved. `price` 119, `bestPrice` 112, `discountedPrice` 111.90. Coupon `DEMO-PB-BEA1`. |
| `DEMO-CAPPED` | `https://example.com/products/capped-sku` | Approved. `price` 100, `bestPrice` 80, `discountedPrice` 90. The offer does not undercut `bestPrice`. Coupon `DEMO-PB-CAP1`. |
| `DEMO-NO-OFFER` | `https://example.com/products/no-offer-sku` | `no_offer`. No coupon. Do not invent one. |

`server.json` is the manifest for the official MCP registry. `smithery.yaml` is the stdio start command for Smithery. Neither file publishes the server. Submitting them is a separate step after the package is on PyPI.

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