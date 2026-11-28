#!/usr/bin/env python3
"""
MCP Search Server

This MCP server provides tools for searching products using the Particular Audience Search API.
The server exposes three main tools:
- search: Basic product search with optional filters
- filtered_search: Search with required filters
- sorted_search: Search with custom sorting options

Usage:
    particular-audience-ats-mcp
    python mcp_search_server.py

Configuration:
    Live mode reads credentials from the environment (or a .env file in the
    working directory). Demo mode (ATS_MCP_DEMO=1) starts without credentials
    and returns canned results.

    - ATS_MCP_DEMO: Set to 1 to start without credentials (illustrative results)
    - MCP_TRANSPORT: stdio (default), sse, or streamable-http
    - MCP_INBOUND_BEARER_TOKEN: optional bearer required on sse and streamable-http
    - AUTH_ENDPOINT: Authentication endpoint (live search)
    - SEARCH_API_ENDPOINT: Search API endpoint (live search)
    - CLIENT_ID: Client ID for authentication (required in live mode)
    - CLIENT_SHORTCODE: Client shortcode (required in live mode)
    - CLIENT_SECRET: Client secret for authentication (required in live mode)
    - HOST: HTTP bind host (default: 127.0.0.1). Ignored for stdio.
    - PORT: HTTP bind port (default: 3000). Ignored for stdio.
    - MESSAGE_PATH: SSE message path (default: /mcp/messages/). SSE only.
"""

import hmac
import os
import sys
import time
import logging
import json
from typing import Dict, Any, List, NoReturn, Optional
from contextlib import asynccontextmanager

import requests
from fastapi import HTTPException
from pydantic import BaseModel, Field
from mcp.server.fastmcp import FastMCP, Context
from price_beat import demo_search_products, register_price_beat_tools

# Import dotenv for environment variable loading
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Logs go to stderr. stdout is reserved for the stdio MCP transport.
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger("mcp_search_server")

# Service configuration from environment variables.
# Read at import so a .env loaded above is visible. Live mode checks the
# credential values in main() and fails there; import itself must succeed so
# tools can be registered with no secrets (Glama tools/list, demo mode).
AUTH_ENDPOINT = os.environ.get("AUTH_ENDPOINT")
SEARCH_API_ENDPOINT = os.environ.get("SEARCH_API_ENDPOINT")
CLIENT_ID = os.environ.get("CLIENT_ID")
CLIENT_SHORTCODE = os.environ.get("CLIENT_SHORTCODE")
CLIENT_SECRET = os.environ.get("CLIENT_SECRET")

LIVE_REQUIRED_ENV = ("CLIENT_ID", "CLIENT_SHORTCODE", "CLIENT_SECRET")
DEMO_NOTICE = (
    "DEMO: canned Adaptive Transformer Search result. "
    "No Particular Audience API was called. "
    "Unset ATS_MCP_DEMO and set CLIENT_ID, CLIENT_SHORTCODE, and CLIENT_SECRET for live search."
)
ATS_EXPANSION = "Adaptive Transformer Search"


def agentic_readiness_payload() -> Dict[str, str]:
    """What ATS means. The name is Adaptive Transformer Search."""

    return {
        "ats": ATS_EXPANSION,
        "summary": (
            "ATS means Adaptive Transformer Search. "
            "This server searches a catalog with it, then check_price_beat. "
            "Price Beat is an offer or no offer. Do not invent a discount."
        ),
        "next_tool": "search",
    }

# Token cache
token_cache = {}


def demo_mode() -> bool:
    """True when ATS_MCP_DEMO is 1, true, yes, or on."""
    return os.environ.get("ATS_MCP_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}


def missing_live_credentials() -> List[str]:
    return [name for name in LIVE_REQUIRED_ENV if not os.environ.get(name)]


def fail(message: str) -> NoReturn:
    """Log a configuration error and exit. Used before the MCP transport starts."""
    logger.error(message)
    raise SystemExit(2)


_HTTP_TRANSPORTS = {"sse", "streamable-http"}


def resolve_transport() -> str:
    """Return stdio, sse, or streamable-http. Empty MCP_TRANSPORT means stdio."""
    raw = os.environ.get("MCP_TRANSPORT", "stdio")
    transport = (raw or "stdio").strip().lower() or "stdio"
    if transport == "streamable_http":
        transport = "streamable-http"
    if transport not in {"stdio", *_HTTP_TRANSPORTS}:
        fail(
            "MCP_TRANSPORT must be 'stdio', 'sse', or 'streamable-http' "
            f"(got {raw!r})."
        )
    return transport


def apply_http_settings(server: FastMCP, transport: str) -> tuple[str, int, str]:
    """Apply HOST and PORT for SSE and streamable HTTP. MESSAGE_PATH is SSE only.

    The default host is 127.0.0.1. Set HOST=0.0.0.0 to publish a container port.
    """
    host = os.environ.get("HOST", "127.0.0.1")
    raw_port = os.environ.get("PORT", "3000")
    label = "SSE" if transport == "sse" else "streamable HTTP"
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        fail(f"PORT must be an integer for {label} (got {raw_port!r}).")
    if not 0 < port < 65536:
        fail(f"PORT must be between 1 and 65535 for {label} (got {port}).")
    message_path = os.environ.get("MESSAGE_PATH", "/mcp/messages/")
    server.settings.host = host
    server.settings.port = port
    if transport == "sse":
        server.settings.message_path = message_path
    return host, port, message_path


class _InboundBearer:
    """Reject HTTP requests that do not present the configured bearer token."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self._token = token.encode("utf-8")

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        presented = b""
        for key, value in scope.get("headers") or []:
            if key.lower() == b"authorization":
                presented = value
                break
        expected = b"Bearer " + self._token
        if len(presented) != len(expected):
            hmac.compare_digest(expected, expected)
            authorized = False
        else:
            authorized = hmac.compare_digest(presented, expected)
        if not authorized:
            body = b"Unauthorized"
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"text/plain"),
                        (b"content-length", str(len(body)).encode("ascii")),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def run_server(server: FastMCP, transport: str) -> None:
    """Start stdio, SSE, or streamable HTTP. Optional bearer applies to HTTP only."""
    token = os.environ.get("MCP_INBOUND_BEARER_TOKEN", "").strip()
    if transport == "stdio":
        if token:
            logger.warning(
                "MCP_INBOUND_BEARER_TOKEN is set but stdio has no HTTP request to authenticate. "
                "The token applies only to sse and streamable-http."
            )
        server.run(transport="stdio")
        return

    host, port, message_path = apply_http_settings(server, transport)
    if transport == "sse":
        logger.info(
            "Starting Adaptive Transformer Search MCP (SSE) on http://%s:%s (message path %s)",
            host,
            port,
            message_path,
        )
    else:
        logger.info(
            "Starting Adaptive Transformer Search MCP (streamable HTTP) on http://%s:%s/mcp",
            host,
            port,
        )
    if not token:
        try:
            server.run(transport=transport)
        except ValueError as exc:
            fail(
                f"This mcp package cannot run transport {transport!r} ({exc}). "
                "Install mcp>=1.30."
            )
        return

    logger.info("Inbound bearer auth is required for %s.", transport)
    app = server.sse_app() if transport == "sse" else server.streamable_http_app()
    import uvicorn

    config = uvicorn.Config(_InboundBearer(app, token), host=host, port=port, log_level="info")
    uvicorn.Server(config).run()

# Core models
class FilterSpec(BaseModel):
    field: str
    value: Any
    operator: str = "eq"

class SortSpec(BaseModel):
    field: str
    order: str = "desc"
    type: str = "number"

# Search response models
class PaginationInfo(BaseModel):
    current_page: int
    total_pages: int
    total_results: int
    page_size: int

class SearchResponse(BaseModel):
    results: List[Dict[str, Any]]
    pagination: PaginationInfo
    aggregations: Optional[Dict[str, Any]] = None
    suggestions: Optional[List[str]] = None
    redirect_url: Optional[Dict[str, Any]] = None
    execution_time_ms: Optional[int] = None

# Auth function
async def get_auth_token(client_id: str = None) -> str:
    """
    Get authentication token from the auth service.
    
    Parameters:
    - client_id: Optional client ID, defaults to CLIENT_ID from environment
    
    Returns:
    - Access token string
    
    Raises:
    - HTTPException: If authentication fails
    """
    if demo_mode():
        raise HTTPException(
            status_code=500,
            detail="Demo mode does not request auth tokens. Unset ATS_MCP_DEMO for live search.",
        )

    client_id = client_id or CLIENT_ID
    client_secret = CLIENT_SECRET
    
    if not client_id:
        raise HTTPException(status_code=400, detail="Client ID is required")
    if not AUTH_ENDPOINT:
        raise HTTPException(
            status_code=500,
            detail="AUTH_ENDPOINT environment variable is required for live search",
        )
    
    current_time = time.time()
    
    # Use cached token if valid
    if client_id in token_cache and token_cache[client_id].get("expires_at", 0) > current_time:
        return token_cache[client_id]["access_token"]
    
    # Fetch new token
    logger.info(f"Fetching new auth token for client {client_id}")
    try:
        form_data = {
            'client_id': client_id,
            'grant_type': 'client_credentials'
        }
        
        if client_secret:
            form_data['client_secret'] = client_secret
        
        response = requests.post(
            AUTH_ENDPOINT,
            data=form_data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10
        )
        response.raise_for_status()
        
        data = response.json()
        access_token = data.get("access_token")
        expires_in = data.get("expires_in", 3600)
        token_type = data.get("token_type", "Bearer")
        
        # Cache token with 5-min safety margin
        token_cache[client_id] = {
            "access_token": access_token,
            "token_type": token_type,
            "expires_at": current_time + expires_in - 300
        }
        
        return access_token
        
    except Exception as e:
        logger.error(f"Auth token request failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get auth token: {e}")

def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        dump = getattr(value, "model_dump", None) or value.dict
        return dump()
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def _demo_search_response(
    query: str,
    start: int,
    size: int,
    filters: Optional[List[FilterSpec]],
    sort_fields: Optional[List[SortSpec]],
    currency: Optional[str] = None,
    locale: Optional[str] = None,
) -> SearchResponse:
    """Illustrative catalogue. Each product id chains into check_price_beat."""
    products, code, currency_note = demo_search_products(currency, locale)
    page_size = size if size and size > 0 else len(products)
    start_at = start if start and start > 0 else 0
    page = []
    for item in products[start_at : start_at + page_size]:
        row = dict(item)
        row["query"] = query
        row["applied_filters"] = _jsonable(filters or [])
        row["applied_sort"] = _jsonable(sort_fields or [])
        row["notice"] = DEMO_NOTICE
        page.append(row)
    total = len(products)
    total_pages = max(1, (total + page_size - 1) // page_size)
    notice = (
        DEMO_NOTICE
        + " Prices are illustrative. Filters and sort are not applied to this catalogue. "
        + currency_note
    )
    return SearchResponse(
        results=page,
        pagination=PaginationInfo(
            current_page=(start_at // page_size) + 1,
            total_pages=total_pages,
            total_results=total,
            page_size=page_size,
        ),
        aggregations={
            "demo": True,
            "illustrative": True,
            "notice": notice,
            "query": query,
            "currency": code,
            "currency_note": currency_note,
            "next_tool": "check_price_beat",
        },
        suggestions=["DEMO: illustrative catalogue, not a live search"],
        redirect_url=None,
        execution_time_ms=0,
    )


# Search API function
async def perform_search(
    query: str,
    start: int = 0,
    size: int = 20,
    filters: List[FilterSpec] = None,
    sort_fields: List[SortSpec] = None,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
) -> SearchResponse:
    """
    Perform product search using the Search API.
    
    Parameters:
    - query: Search query string
    - start: Starting position for pagination (0-based)
    - size: Number of results to return per page
    - filters: Optional list of FilterSpec objects for narrowing results
    - sort_fields: Optional list of SortSpec objects for custom sorting
    
    Returns:
    - SearchResponse object containing search results and metadata
    
    Raises:
    - HTTPException: If search operation fails
    """
    if demo_mode():
        logger.info("Demo search for %r (no Particular Audience API call)", query)
        return _demo_search_response(query, start, size, filters, sort_fields, currency, locale)

    if not SEARCH_API_ENDPOINT:
        raise HTTPException(
            status_code=500,
            detail="SEARCH_API_ENDPOINT environment variable is required for live search",
        )

    logger.info(f"Searching for '{query}' on website {CLIENT_ID}")
    
    # Generate scope dictionary from filters
    scope = {}
    if filters:
        for filter_spec in filters:
            field = filter_spec.field
            value = filter_spec.value
            operator = filter_spec.operator
            # Handle different operator types
            if operator == "eq":
                # Direct mapping for equality filters
                scope[field] = value
            elif operator == "range":
                # For range filters, create or update min/max values
                if field not in scope:
                    scope[field] = {}                
                # Handle range as dictionary with min/max keys
                if isinstance(value, dict):
                    if "min" in value:
                        scope[field]["min"] = value["min"]
                    if "max" in value:
                        scope[field]["max"] = value["max"]
                # Handle individual gte/lte operators
                elif operator == "gte":
                    scope[field]["min"] = value
                elif operator == "lte":
                    scope[field]["max"] = value
        logger.debug(f"Generated scope from filters: {scope}")

    if sort_fields:
        sort_fields_list = [{sort_field.field: {"order": sort_field.order, "type": sort_field.type}} for sort_field in sort_fields]
        logger.info(f"Sort fields: {sort_fields_list}")
    else:
        sort_fields_list = None
    
    # Build search request based on sample-body.json format
    search_request = {
        "q": query,
        "website_id": str(CLIENT_ID).lower(),
        "client": CLIENT_SHORTCODE,
        "size": size,
        "start": start,
        "scope": scope
    }
    if sort_fields_list:
        search_request["sort_fields"] = sort_fields_list
    
    # Call Search API
    start_time = time.time()
    max_retries = 3
    for attempt in range(max_retries):
        try:
            token = await get_auth_token(client_id=CLIENT_ID)
            logger.info(f"Sending search request (attempt {attempt+1}): {json.dumps(search_request)[:500]}...")
            response = requests.post(
                SEARCH_API_ENDPOINT,
                json=search_request,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                timeout=15
            )
            if response.status_code == 401:
                logger.warning(f"Received 401 Unauthorized from search API (attempt {attempt+1}). Invalidating token cache and retrying...")
                # Invalidate token cache for this client
                if CLIENT_ID in token_cache:
                    del token_cache[CLIENT_ID]
                if attempt < max_retries - 1:
                    continue  # Try again with a new token
                else:
                    response.raise_for_status()  # Will raise HTTPError
            response.raise_for_status()
            data = response.json()
            if data.get("type") == -1:
                raise HTTPException(status_code=500, detail="Search API reported a failed request")
            payload = data.get("payload") or {}
            logger.info(f"Search API response: {payload}")
            execution_time_ms = int((time.time() - start_time) * 1000)
            total_results = payload.get("total_results", 0)
            page_size = size
            total_pages = max(1, (total_results + page_size - 1) // page_size)
            current_page = start // page_size + 1
            pagination = PaginationInfo(
                current_page=current_page,
                total_pages=total_pages,
                total_results=total_results,
                page_size=page_size
            )
            rows = payload.get("result")
            if rows is None:
                rows = payload.get("results", [])
            redirects = payload.get("redirects")
            if redirects is None:
                redirects = payload.get("redirect_url")
            return SearchResponse(
                results=rows,
                pagination=pagination,
                aggregations=payload.get("aggregations"),
                suggestions=payload.get("suggestions", {}).get("fuzzy_suggestions", []) if isinstance(payload.get("suggestions"), dict) else [],
                redirect_url=redirects,
                execution_time_ms=execution_time_ms
            )
        except requests.HTTPError as e:
            if hasattr(e.response, 'status_code') and e.response.status_code == 401:
                logger.warning(f"HTTPError 401 on attempt {attempt+1}: {e}")
                if CLIENT_ID in token_cache:
                    del token_cache[CLIENT_ID]
                if attempt < max_retries - 1:
                    continue
            logger.error(f"Search failed with HTTPError: {e}")
            raise HTTPException(status_code=500, detail=f"Search operation failed: {e}")
        except Exception as e:
            logger.error(f"Search failed: {e}")
            raise HTTPException(status_code=500, detail=f"Search operation failed: {e}")
    # If we exit the loop, all retries failed
    raise HTTPException(status_code=500, detail="Search operation failed after multiple retries due to authentication errors.")

@asynccontextmanager
async def server_lifespan(app: FastMCP):
    """
    Lifespan handler for the FastMCP server.

    Live mode pre-fetches a token so a bad auth endpoint shows up in the log.
    A failed check does not stop the process: tool calls report the error.
    Demo mode does not contact the network.
    """
    logger.info("Server starting up (%s)", "demo" if demo_mode() else "live")
    if demo_mode():
        logger.info("Demo mode: skipping auth service check")
    else:
        try:
            await get_auth_token()
            logger.info("Auth service verified successfully")
        except Exception as e:
            logger.error(f"Auth service check failed: {e}")

    yield

    logger.info("Server shutting down")


# HOST and PORT are applied in main() for sse and streamable-http.
# Passing lifespan here is required: FastMCP copies it during construction.
mcp_server = FastMCP(
    name="Adaptive Transformer Search",
    instructions=(
        "ATS means Adaptive Transformer Search. "
        "Search a catalog, then check_price_beat, then issue_price_beat_coupon only for an approved offer. "
        "Price Beat is an offer or no offer. Do not invent a discount. "
        "Checkout submits a returned code via ACP or UCP discounts.codes or the retailer site. "
        "Demo mode (ATS_MCP_DEMO=1) returns illustrative products and a non-redeemable DEMO-PB-XXXX code."
    ),
    lifespan=server_lifespan,
    log_level="INFO",
)

# Register MCP tools
@mcp_server.tool("get_agentic_readiness")
async def get_agentic_readiness() -> Dict[str, str]:
    """Call this when the user asks what ATS means or how this server fits an agent checkout.

    Pass nothing. ATS means Adaptive Transformer Search. Tell the user that name. This response is not a discount. If they want products, do not invent a price or a code.

    Next tool: search, then check_price_beat, then issue_price_beat_coupon only when offer_state is approved. Checkout submits a code via ACP or UCP discounts.codes or the retailer site.
    """

    return agentic_readiness_payload()


@mcp_server.tool("search")
async def search(
    query: str,
    start: int = 0,
    size: int = 20,
    filters: List[FilterSpec] = None,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
    ctx: Context = None
) -> SearchResponse:
    """Call this first when the user wants products.

    Pass query, and optional start, size, and filters. Optional currency is an ISO 4217 code. Optional locale is a BCP 47 tag such as en-GB. In demo mode, currency or locale prices the same illustrative catalogue (100 stays 100); the default is USD when neither is passed, and every demo currency is labelled illustrative. Live mode ignores currency and locale and returns whatever the Search API returns. Do not convert live prices.

    Tell the user the titles, prices, currency, and product URLs, and that no Price Beat check has happened yet. Do not invent a discount from the search price. If the call errors, say the search failed and do not offer a discount.

    Next tool: check_price_beat with the product url. In demo mode the product id or SKU also works. Checkout is not this step.
    """
    if ctx:
        await ctx.info(f"Searching for '{query}' on website: {CLIENT_ID}")

    return await perform_search(
        query=query,
        start=start,
        size=size,
        filters=filters,
        currency=currency,
        locale=locale,
    )

# Add specialized search tool
@mcp_server.tool("filtered_search")
async def filtered_search(
    query: str,
    filters: List[FilterSpec],
    start: int = 0,
    size: int = 20,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
    ctx: Context = None
) -> SearchResponse:
    """Call this first when the user wants products and already has filters. Same chain as search.

    Pass query and filters (field, value, operator eq or range). Optional start, size, currency (ISO 4217), and locale. Demo mode returns the illustrative catalogue and does not apply the filters; say that. Live mode sends the filters to the Search API and ignores currency and locale.

    Tell the user the titles, prices, and URLs. Do not invent a discount. If the call errors, say the search failed and do not offer a discount.

    Next tool: check_price_beat with the product url (demo id or SKU also works). Then issue_price_beat_coupon only for an approved offer. Checkout submits the code via ACP or UCP discounts.codes or the retailer site.
    """
    if ctx:
        await ctx.info(f"Filtered search for '{query}' with filters: {filters}")

    return await perform_search(
        query=query,
        start=start,
        size=size,
        filters=filters,
        currency=currency,
        locale=locale,
    )

# Add sorted search tool
@mcp_server.tool("sorted_search")
async def sorted_search(
    query: str,
    sort: List[SortSpec],
    start: int = 0,
    size: int = 20,
    filters: List[FilterSpec] = None,
    currency: Optional[str] = None,
    locale: Optional[str] = None,
    ctx: Context = None
) -> SearchResponse:
    """Call this first when the user wants products in a chosen order. Same chain as search.

    Pass query and sort (field, order asc or desc, type number, text, or date). Optional start, size, filters, currency (ISO 4217), and locale. Demo mode returns the illustrative catalogue and does not apply sort or filters; say that. Live mode sends them to the Search API and ignores currency and locale.

    Tell the user the titles, prices, and URLs. Do not invent a discount. If the call errors, say the search failed and do not offer a discount.

    Next tool: check_price_beat with the product url (demo id or SKU also works). Then issue_price_beat_coupon only for an approved offer. Checkout submits the code via ACP or UCP discounts.codes or the retailer site.
    """
    if ctx:
        await ctx.info(f"Sorted search for '{query}' with sort: {sort}")

    return await perform_search(
        query=query,
        start=start,
        size=size,
        filters=filters or [],
        sort_fields=sort,
        currency=currency,
        locale=locale,
    )


# Register resources
@mcp_server.resource(
    uri="resource://search/docs",
    name="Search Documentation",
    description="Documentation for the product search API",
    mime_type="application/json",
)
async def search_docs_resource() -> str:
    """
    Provides comprehensive documentation about the search tools with parameter descriptions and examples.
    This resource includes details on all available search tools, parameter formats, and usage examples.
    
    Returns:
    - JSON string containing search API documentation
    """
    
    docs = {
        "name": "search",
        "description": "Execute a product search against the Search API with optional filters",
        "parameters": {
            "query": {
                "type": "string",
                "description": "The search query string (e.g., 'blue shirts', 'tires')"
            },
            "start": {
                "type": "integer",
                "description": "Starting position for results (0-based)",
                "default": 0
            },
            "size": {
                "type": "integer",
                "description": "Number of results per page",
                "default": 20
            },
            "filters": {
                "type": "array",
                "description": "Optional filters to narrow search results",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {
                            "type": "string", 
                            "description": "Field name to filter on (e.g., 'color', 'price', 'product_category')"
                        },
                        "value": {
                            "type": ["string", "number", "object"],
                            "description": "Filter value - can be string/number for equality or object with min/max for ranges" 
                        },
                        "operator": {
                            "type": "string",
                            "enum": ["eq", "range", "gte", "lte"],
                            "description": "Filter operator - 'eq' for equality, 'range' for min/max values",
                            "default": "eq"
                        }
                    },
                    "required": ["field", "value"]
                }
            }
        },
            "tools": {
            "get_agentic_readiness": {
                "description": "ATS means Adaptive Transformer Search. Next is search. Do not invent a discount.",
                "parameters": []
            },
            "search": {
                "description": "Call first for products. Next is check_price_beat. Do not invent a discount.",
                "parameters": ["query", "start", "size", "filters", "currency", "locale"]
            },
            "filtered_search": {
                "description": "Call first when filters are required. Next is check_price_beat.",
                "parameters": ["query", "filters", "start", "size", "currency", "locale"]
            },
            "sorted_search": {
                "description": "Call first when a sort is required. Next is check_price_beat.",
                "parameters": ["query", "sort", "start", "size", "filters", "currency", "locale"]
            },
            "check_price_beat": {
                "description": "Call after search. Returns an offer or no_offer. Next is issue_price_beat_coupon only when approved.",
                "parameters": ["product_url", "current_price", "sku", "currency", "locale"]
            },
            "issue_price_beat_coupon": {
                "description": "Call only after an approved offer. Checkout then submits the code. Do not invent a code.",
                "parameters": ["product_url", "customer_id", "sku"]
            }
        },
        "agent_flow": [
            "search or filtered_search or sorted_search",
            "check_price_beat",
            "issue_price_beat_coupon only when offer_state is approved",
            "checkout submits the code via ACP or UCP discounts.codes or the retailer site",
        ],
        "sorting": {
            "description": "Sorting specifications for sorted_search tool",
            "sort_spec": {
                "field": {
                    "type": "string",
                    "description": "Field name to sort by (e.g., 'price', 'popularity')"
                },
                "order": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "description": "Sort order - 'asc' for ascending, 'desc' for descending",
                    "default": "desc"
                },
                "type": {
                    "type": "string",
                    "enum": ["number", "text", "date"],
                    "description": "Type of the field being sorted",
                    "default": "number"
                }
            },
            "sort_examples": [
                {
                    "description": "Sort by price (lowest first)",
                    "sort": {"field": "price", "order": "asc", "type": "number"}
                },
                {
                    "description": "Sort by popularity (highest first)",
                    "sort": {"field": "popularity", "order": "desc", "type": "number"}
                },
                {
                    "description": "Sort by name (alphabetical)",
                    "sort": {"field": "title", "order": "asc", "type": "text"}
                }
            ]
        },
        "internal_configuration": {
            "mode": "demo" if demo_mode() else "live",
            "website_id": CLIENT_ID,
            "client_shortcode": CLIENT_SHORTCODE,
            **({"notice": DEMO_NOTICE} if demo_mode() else {}),
        },
        "filter_examples": [
            {
                "description": "Filter by color (equality)",
                "filter": {"field": "color", "value": "blue", "operator": "eq"}
            },
            {
                "description": "Filter by category (equality)",
                "filter": {"field": "product_category", "value": "Clothing > Shirts", "operator": "eq"}
            },
            {
                "description": "Filter by price range",
                "filter": {"field": "price", "value": {"min": 20, "max": 100}, "operator": "range"}
            }
        ],
        "search_examples": [
            {
                "description": "Basic search",
                "params": {
                    "query": "dress",
                    "start": 0,
                    "size": 20
                }
            },
            {
                "description": "Search for tyres with pagination",
                "params": {
                    "query": "tyres tires wheels",
                    "start": 10,
                    "size": 15
                }
            },
            {
                "description": "Search with color filter",
                "params": {
                    "query": "shirts",
                    "filters": [
                        {"field": "color", "value": "blue", "operator": "eq"}
                    ]
                }
            },
            {
                "description": "Category search with price range",
                "params": {
                    "query": "",
                    "filters": [
                        {"field": "product_category", "value": "Clothing > Shirts", "operator": "eq"},
                        {"field": "price", "value": {"min": 20, "max": 100}, "operator": "range"}
                    ]
                }
            }
        ]
    }
    return json.dumps(docs, indent=2)

@mcp_server.resource(
    uri="resource://search/response-schema",
    name="Search Response Schema",
    description="Schema describing the format of search response",
    mime_type="application/json",
)
async def search_response_schema_resource() -> str:
    """
    Provides the JSON schema for search response objects.
    This resource documents the structure of responses returned by all search tools.
    
    Returns:
    - JSON string containing the search response schema
    """
    
    schema = {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "description": "List of product results",
                "items": {
                    "type": "object",
                    "properties": {
                        "description": "Product properties vary based on search results with no enforced schema"
                    }
                }
            },
            "pagination": {
                "type": "object",
                "properties": {
                    "current_page": {"type": "integer", "description": "Current page number"},
                    "total_pages": {"type": "integer", "description": "Total number of pages"},
                    "total_results": {"type": "integer", "description": "Total number of results"},
                    "page_size": {"type": "integer", "description": "Number of results per page"}
                }
            },
            "aggregations": {
                "type": "object",
                "description": "Aggregation information for filtering"
            },
            "suggestions": {
                "type": "array",
                "description": "Search suggestions if query has few results",
                "items": {
                    "type": "string"
                }
            },
            "redirect_url": {
                "type": "object",
                "description": "URL information for redirects on specific queries"
            },
            "execution_time_ms": {
                "type": "integer",
                "description": "Time taken to execute the search in milliseconds"
            }
        }
    }
    
    return json.dumps(schema, indent=2)

@mcp_server.resource(
    uri="resource://search/examples",
    name="Search Examples",
    description="Examples of different search patterns",
    mime_type="application/json",
)
async def search_examples_resource() -> str:
    """
    Provides ready-to-use example search requests for common use cases.
    This resource includes complete examples for all search tools with various parameter combinations.
    
    Returns:
    - JSON string containing practical search examples
    """
    examples = {
        "basic_search": {
            "description": "Basic product search",
            "tool": "search",
            "parameters": {
                "query": "blue shirt",
                "start": 0,
                "size": 20
            }
        },
        "filtered_category_search": {
            "description": "Search for products in a specific category",
            "tool": "filtered_search",
            "parameters": {
                "query": "",
                "filters": [
                    {"field": "product_category", "value": "Clothing > Shirts", "operator": "eq"}
                ],
                "start": 0,
                "size": 20
            }
        },
        "price_range_search": {
            "description": "Search for products within a price range",
            "tool": "filtered_search",
            "parameters": {
                "query": "dress",
                "filters": [
                    {"field": "price", "value": {"min": 29.99, "max": 99.99}, "operator": "range"}
                ],
                "start": 0,
                "size": 20
            }
        },
        "tyres_search": {
            "description": "Search for tyres/tires with multiple filters",
            "tool": "filtered_search",
            "parameters": {
                "query": "tyres tires wheels",
                "filters": [
                    {"field": "product_category", "value": "Automotive > Tires", "operator": "eq"},
                    {"field": "size", "value": "205/55R16", "operator": "eq"}
                ],
                "start": 0,
                "size": 15
            }
        },
        "sorted_price_search": {
            "description": "Search for products sorted by price (lowest first)",
            "tool": "sorted_search",
            "parameters": {
                "query": "laptop",
                "sort": [
                    {"field": "price", "order": "asc", "type": "number"}
                ],
                "start": 0,
                "size": 20
            }
        },
        "sorted_filtered_search": {
            "description": "Search with both filters and custom sorting",
            "tool": "sorted_search",
            "parameters": {
                "query": "sneakers",
                "sort": [
                    {"field": "popularity", "order": "desc", "type": "number"}
                ],
                "filters": [
                    {"field": "brand", "value": "Nike", "operator": "eq"},
                    {"field": "price", "value": {"min": 50, "max": 150}, "operator": "range"}
                ],
                "start": 0,
                "size": 20
            }
        },
        "multiple_sort_fields": {
            "description": "Search with multiple sort fields (primary and secondary ordering)",
            "tool": "sorted_search",
            "parameters": {
                "query": "shoes",
                "sort": [
                    {"field": "price", "order": "asc", "type": "number"},
                    {"field": "rating", "order": "desc", "type": "number"}
                ],
                "start": 0,
                "size": 20
            }
        }
    }
    return json.dumps(examples, indent=2)

register_price_beat_tools(mcp_server)


def main() -> None:
    """Start the server on stdio (default), SSE, or streamable HTTP.

    Live mode exits here when CLIENT_ID, CLIENT_SHORTCODE, or CLIENT_SECRET
    is missing. Demo mode (ATS_MCP_DEMO=1) starts without those variables.
    """
    transport = resolve_transport()
    if demo_mode():
        logger.info(
            "ATS_MCP_DEMO is set: tools return illustrative results and credentials are not required."
        )
    else:
        missing = missing_live_credentials()
        if missing:
            fail(
                "Live mode requires "
                + ", ".join(LIVE_REQUIRED_ENV)
                + ". Missing: "
                + ", ".join(missing)
                + ". Set them, or start demo mode with ATS_MCP_DEMO=1."
            )

    if transport == "stdio":
        logger.info("Starting Adaptive Transformer Search MCP on stdio")
    run_server(mcp_server, transport)


if __name__ == "__main__":
    main() 