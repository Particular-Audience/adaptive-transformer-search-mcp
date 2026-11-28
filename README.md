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

This server is Python. `npx` does not install it and there is no npm package.

The distribution name is `particular-audience-ats-mcp`. After version 0.2.0 is on PyPI and GHCR (see [Maintainer publishing](#maintainer-publishing)), these commands need no git clone.

Demo, no credentials, canned results marked `DEMO`:

```bash
ATS_MCP_DEMO=1 uvx particular-audience-ats-mcp
```

Live search. The process speaks stdio and exits with an error if any of the three client variables is missing:

```bash
AUTH_ENDPOINT=https://your-auth-endpoint.example.com/token \
SEARCH_API_ENDPOINT=https://your-search-api.example.com/search \
CLIENT_ID=your_client_id \
CLIENT_SHORTCODE=your_shortcode \
CLIENT_SECRET=your_secret \
uvx particular-audience-ats-mcp
```

Docker image, demo mode, stdio (no published port):

```bash
docker run --rm -i -e ATS_MCP_DEMO=1 ghcr.io/particular-audience/adaptive-transformer-search-mcp:0.2.0
```

Live Docker uses the same stdio entrypoint. Pass credentials with `--env-file .env` and do not set `ATS_MCP_DEMO`. Add `-p 3000:3000 -e MCP_TRANSPORT=sse` only when you want the SSE transport.

From a checkout, without waiting for PyPI:

```bash
uv sync
ATS_MCP_DEMO=1 uv run particular-audience-ats-mcp
```

### Environment variables

| Variable | When | Default | Purpose |
| --- | --- | --- | --- |
| `ATS_MCP_DEMO` | optional | unset | `1`, `true`, `yes`, or `on` starts without credentials and returns canned demo results. Any other value, including unset, is live mode. |
| `MCP_TRANSPORT` | optional | `stdio` | `stdio` or `sse`. Clients such as Claude Desktop, Cursor, and VS Code use stdio. |
| `AUTH_ENDPOINT` | live | | Token endpoint. |
| `SEARCH_API_ENDPOINT` | live | | Search API endpoint. |
| `CLIENT_ID` | live, required | | Particular Audience client id. Import fails if this is empty and demo mode is off. |
| `CLIENT_SHORTCODE` | live, required | | Client shortcode. Same failure as `CLIENT_ID`. |
| `CLIENT_SECRET` | live, required | | Client secret. Same failure as `CLIENT_ID`. |
| `HOST` | SSE only | `0.0.0.0` | Bind address. Ignored for stdio. |
| `PORT` | SSE only | `3000` | Bind port. Ignored for stdio. |
| `MESSAGE_PATH` | SSE only | `/mcp/messages/` | SSE message POST path. Ignored for stdio. |

Copy `env.sample` to `.env` for local live runs. Do not commit `.env`.

## MCP client configuration

All three snippets are stdio. Leave `MCP_TRANSPORT` unset or set it to `stdio`. Do not set `HOST`, `PORT`, or a URL. Claude Desktop often starts without your shell `PATH`; if `uvx` is not found, set `command` to the absolute path from `which uvx`.

Demo mode is the same JSON with `"ATS_MCP_DEMO": "1"` and without the client secrets.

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
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com/token",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com/search",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "MCP_TRANSPORT": "stdio"
      }
    }
  }
}
```

Logs (macOS): `~/Library/Logs/Claude/mcp-server-adaptive-transformer-search.log`.

### Cursor

User config `~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project:

```json
{
  "mcpServers": {
    "adaptive-transformer-search": {
      "command": "uvx",
      "args": ["particular-audience-ats-mcp"],
      "env": {
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com/token",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com/search",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "MCP_TRANSPORT": "stdio"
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
        "AUTH_ENDPOINT": "https://your-auth-endpoint.example.com/token",
        "SEARCH_API_ENDPOINT": "https://your-search-api.example.com/search",
        "CLIENT_ID": "your_client_id",
        "CLIENT_SHORTCODE": "your_client_shortcode",
        "CLIENT_SECRET": "your_client_secret",
        "MCP_TRANSPORT": "stdio"
      }
    }
  }
}
```

## Glama

`glama.json` lists GitHub user `imonhoque` as a maintainer so the organization repository can be claimed. Glama's sandbox builds the Dockerfile, starts the process, and calls `tools/list`. That start has no Particular Audience secrets, so the Dockerfile admin environment needs `ATS_MCP_DEMO=1`. The image build itself does not take secrets, runs as uid 10001, and defaults to stdio.

After this file is on the default branch:

1. Open the [server listing](https://glama.ai/mcp/servers/Particular-Audience/adaptive-transformer-search-mcp) and claim it from the Score tab as `imonhoque`.
2. On [Admin → Dockerfile](https://glama.ai/mcp/servers/Particular-Audience/adaptive-transformer-search-mcp/admin/dockerfile), keep the repo Dockerfile. Set `ATS_MCP_DEMO=1` for the inspection deploy. For a hosted deployment that should hit the live API, set `AUTH_ENDPOINT`, `SEARCH_API_ENDPOINT`, `CLIENT_ID`, `CLIENT_SHORTCODE`, and `CLIENT_SECRET` as environment values and leave `ATS_MCP_DEMO` unset.
3. Deploy. When the build test starts and lists `search`, `filtered_search`, and `sorted_search`, use Make Release.

Background: [what `glama.json` is](https://glama.ai/blog/2025-07-08-what-is-glamajson), [how to make a release](https://glama.ai/blog/2026-03-15-how-to-make-a-release), and the [MCP FAQ](https://glama.ai/mcp/faq).

## Maintainer publishing

Nothing in this repo publishes a package or pushes an image until a `v*` tag is pushed. `.github/workflows/release.yml` then:

- pushes `ghcr.io/particular-audience/adaptive-transformer-search-mcp` tagged with the version, the major.minor, and `latest`
- publishes `particular-audience-ats-mcp` to PyPI with trusted publishing (OpenID Connect). No PyPI token and no registry password are stored in the repository.

Configure these once, before the first tag:

1. GitHub → Settings → Actions → General → Workflow permissions: allow Actions to create and approve pull requests is unnecessary; the token does need permission to write packages. If the organization default is read-only, either raise this repository's workflow permissions to read and write, or confirm the job-level `packages: write` grant is allowed. The workflow uses `GITHUB_TOKEN` only.
2. After the first GHCR push, open the package `adaptive-transformer-search-mcp`, link it to this repository, and change visibility to public if external `docker pull` should work. New GHCR packages are private.
3. PyPI → your account → Publishing, add a pending publisher for a new project named `particular-audience-ats-mcp`:
   - Owner: `Particular-Audience`
   - Repository name: `adaptive-transformer-search-MCP` (this is the GitHub name, including the capital `MCP`)
   - Workflow name: `release.yml`
   - Environment name: `pypi`
4. GitHub → Settings → Environments → create `pypi`. Do not add secrets. Optionally limit deployment branches to tags matching `v*`.

Tag the release commit (for example `v0.2.0`) and push the tag. Do not create that tag until the commit you want to ship is on the default branch. PyPI and GHCR versions should match `pyproject.toml`.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details. 