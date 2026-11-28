#!/usr/bin/env python3
"""Prove demo mode starts with no credentials and lists search plus check_price_beat.

Run from a checkout after installing the project (so the console script exists):

    uv sync
    uv run python tests/smoke_demo.py

Docker build and a demo `docker run` are included when a Docker daemon is available.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
SERVER_FILE = ROOT / "mcp_search_server.py"
ENTRY_POINT = "particular-audience-ats-mcp"
SEARCH_TOOLS = {"search", "filtered_search", "sorted_search"}
DEMO_TOOLS = SEARCH_TOOLS | {"check_price_beat", "issue_price_beat_coupon", "get_agentic_readiness"}
LIVE_TOOLS = SEARCH_TOOLS | {"get_agentic_readiness"}
EXPECTED_RESOURCES = {
    "resource://search/docs",
    "resource://search/response-schema",
    "resource://search/examples",
}
LIVE_CREDENTIALS = ("CLIENT_ID", "CLIENT_SHORTCODE", "CLIENT_SECRET")


def base_env(**overrides: str) -> dict[str, str]:
    """Environment for a child server. Parent credentials are not copied."""
    env: dict[str, str] = {}
    for key in ("PATH", "HOME", "LANG", "LC_ALL"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(overrides)
    return env


def assert_packaging() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if project["name"] != "particular-audience-ats-mcp":
        raise AssertionError(f"distribution name is {project['name']!r}")
    if project["version"] != "0.2.0":
        raise AssertionError(f"version is {project['version']!r}")
    script = project["scripts"].get(ENTRY_POINT)
    if script != "mcp_search_server:main":
        raise AssertionError(f"console script is {script!r}")

    glama = json.loads((ROOT / "glama.json").read_text(encoding="utf-8"))
    if glama.get("maintainers") != ["imonhoque"]:
        raise AssertionError(f"glama.json maintainers are {glama.get('maintainers')!r}")
    if glama.get("$schema") != "https://glama.ai/mcp/schemas/server.json":
        raise AssertionError("glama.json schema does not match the Glama server schema")

    registry = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    if registry.get("name") != "io.github.particular-audience/adaptive-transformer-search-mcp":
        raise AssertionError(f"server.json name is {registry.get('name')!r}")
    description = registry.get("description") or ""
    if not description or len(description) > 100:
        raise AssertionError(f"server.json description length is {len(description)}")
    if registry.get("version") != project["version"]:
        raise AssertionError("server.json version does not match pyproject")
    packages = registry.get("packages") or []
    if not packages or packages[0].get("identifier") != "particular-audience-ats-mcp":
        raise AssertionError(f"server.json packages are {packages!r}")
    if (packages[0].get("transport") or {}).get("type") != "stdio":
        raise AssertionError("server.json package transport is not stdio")

    smithery = (ROOT / "smithery.yaml").read_text(encoding="utf-8")
    if "startCommand" not in smithery or "stdio" not in smithery:
        raise AssertionError("smithery.yaml is missing a stdio start command")
    if "ATS_MCP_DEMO" not in smithery:
        raise AssertionError("smithery.yaml does not show demo mode")


def require_entry_point() -> str:
    found = shutil.which(ENTRY_POINT)
    if not found:
        raise AssertionError(
            f"{ENTRY_POINT} is not on PATH. Install the project first (`uv sync`)."
        )
    return found


def _text(result) -> str:
    chunks = [block.text for block in result.content if getattr(block, "type", None) == "text"]
    if not chunks:
        raise AssertionError(f"tool result had no text content: {result}")
    return "\n".join(chunks)


async def _session_checks(command: str, args: list[str], env: dict[str, str], cwd: str) -> None:
    params = StdioServerParameters(command=command, args=args, env=env, cwd=cwd)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            names = {tool.name for tool in listed.tools}
            if names != DEMO_TOOLS:
                raise AssertionError(f"tools/list returned {sorted(names)}")
            for tool in listed.tools:
                text = tool.description or ""
                if "Next" not in text and "next" not in text:
                    raise AssertionError(f"{tool.name} description does not say what comes next: {text!r}")

            readiness = await session.call_tool("get_agentic_readiness", {})
            if readiness.isError:
                raise AssertionError(f"get_agentic_readiness failed: {_text(readiness)}")
            readiness_text = _text(readiness)
            if "Adaptive Transformer Search" not in readiness_text:
                raise AssertionError(f"readiness omitted Adaptive Transformer Search: {readiness_text}")
            if "Agentic Transaction Surface" in readiness_text:
                raise AssertionError(f"readiness used the wrong ATS expansion: {readiness_text}")

            resources = await session.list_resources()
            uris = {str(item.uri) for item in resources.resources}
            if uris != EXPECTED_RESOURCES:
                raise AssertionError(f"resources/list returned {sorted(uris)}")

            prompts = await session.list_prompts()
            if prompts.prompts:
                raise AssertionError(f"expected no prompts, got {prompts.prompts}")

            checks = [
                ("search", {"query": "walking shoes", "size": 2}, "walking shoes"),
                (
                    "filtered_search",
                    {
                        "query": "shirts",
                        "filters": [{"field": "color", "value": "blue", "operator": "eq"}],
                    },
                    "shirts",
                ),
                (
                    "sorted_search",
                    {
                        "query": "laptop",
                        "sort": [{"field": "price", "order": "asc", "type": "number"}],
                    },
                    "laptop",
                ),
            ]
            for tool_name, arguments, query in checks:
                result = await session.call_tool(tool_name, arguments)
                if result.isError:
                    raise AssertionError(f"{tool_name} failed in demo mode: {_text(result)}")
                payload = json.loads(_text(result))
                if payload.get("aggregations", {}).get("demo") is not True:
                    raise AssertionError(f"{tool_name} payload is not marked demo: {payload}")
                notice = payload["aggregations"].get("notice", "")
                if "DEMO" not in notice or "No Particular Audience API was called" not in notice:
                    raise AssertionError(f"{tool_name} notice is not clearly demo: {notice!r}")
                results = payload.get("results") or []
                if len(results) < 2:
                    raise AssertionError(f"{tool_name} did not return several demo products: {results}")
                for hit in results:
                    for field in ("id", "sku", "title", "url", "price", "currency"):
                        if not hit.get(field):
                            raise AssertionError(f"{tool_name} hit is missing {field}: {hit}")
                    if hit.get("demo") is not True or "example.com" not in hit["url"]:
                        raise AssertionError(f"{tool_name} hit is not an illustrative example.com product: {hit}")
                    if "Illustrative" not in (hit.get("currency_note") or ""):
                        raise AssertionError(f"{tool_name} currency is not labelled illustrative: {hit}")
                if payload["aggregations"].get("query") != query:
                    raise AssertionError(f"{tool_name} did not echo query {query!r}: {payload['aggregations']}")

            priced = await session.call_tool(
                "search",
                {"query": "walking shoes", "size": 10, "currency": "GBP"},
            )
            if priced.isError:
                raise AssertionError(f"currency search failed: {_text(priced)}")
            priced_body = json.loads(_text(priced))
            if priced_body["aggregations"].get("currency") != "GBP":
                raise AssertionError(f"demo currency was not GBP: {priced_body['aggregations']}")
            if any(hit.get("currency") != "GBP" or hit.get("price") != "100.00" for hit in priced_body["results"] if hit.get("id") == "DEMO-SELF"):
                raise AssertionError(f"self-discount example was not 100 GBP: {priced_body['results']}")

            beat = await session.call_tool(
                "check_price_beat",
                {"product_url": "DEMO-SELF", "currency": "GBP"},
            )
            if beat.isError:
                raise AssertionError(f"demo price beat failed: {_text(beat)}")
            decision = json.loads(_text(beat))
            if decision.get("offer_state") != "approved" or decision.get("simulation") is not True:
                raise AssertionError(f"demo offer was not an approved simulation: {decision}")
            if decision.get("price") != "100" or decision.get("discountedPrice") != "95":
                raise AssertionError(f"self-discount was not 100 to 95: {decision}")
            if decision.get("currency") != "GBP" or "Illustrative" not in (decision.get("currency_note") or ""):
                raise AssertionError(f"demo currency was not illustrative GBP: {decision}")
            if "SIMULATION" not in (decision.get("notice") or ""):
                raise AssertionError(f"demo offer was not labelled simulation: {decision}")
            if decision.get("application_state") != "not_applied" or decision.get("agent_redeems") is not False:
                raise AssertionError(f"demo offer claims the discount is applied or redeemed: {decision}")
            if not decision.get("reason"):
                raise AssertionError(f"demo offer did not relay a reason: {decision}")

            coupon = await session.call_tool(
                "issue_price_beat_coupon",
                {"product_url": "DEMO-SELF", "customer_id": "demo-customer"},
            )
            if coupon.isError:
                raise AssertionError(f"demo coupon failed: {_text(coupon)}")
            issued = json.loads(_text(coupon))
            payload_code = issued.get("payload") or ""
            if not issued.get("issued") or not payload_code.startswith("DEMO-PB-") or len(payload_code) != len("DEMO-PB-XXXX"):
                raise AssertionError(f"demo coupon was not DEMO-PB-XXXX: {issued}")
            if issued.get("simulation") is not True or issued.get("code_redeemable") is not False:
                raise AssertionError(f"demo coupon was not a non-redeemable simulation: {issued}")
            if issued.get("validity_window") != "30 minutes" or "demo value" not in (issued.get("validity_note") or "").lower():
                raise AssertionError(f"demo validity was not labelled: {issued}")

            none = await session.call_tool(
                "check_price_beat",
                {"product_url": "https://example.com/products/no-offer-sku"},
            )
            if none.isError:
                raise AssertionError(f"demo no-offer failed: {_text(none)}")
            no_offer = json.loads(_text(none))
            if no_offer.get("offer_state") != "no_offer":
                raise AssertionError(f"expected no_offer: {no_offer}")
            refused = await session.call_tool(
                "issue_price_beat_coupon",
                {"product_url": "https://example.com/products/no-offer-sku", "customer_id": "demo-customer"},
            )
            if refused.isError:
                raise AssertionError(f"demo no-offer coupon failed: {_text(refused)}")
            refusal = json.loads(_text(refused))
            if refusal.get("issued") is not False or refusal.get("payload"):
                raise AssertionError(f"no-offer invented a code: {refusal}")


async def demo_lists_tools(command: str, args: list[str]) -> None:
    """ATS_MCP_DEMO=1, no credentials, and a garbage PORT that only SSE would parse."""
    env = base_env(ATS_MCP_DEMO="1", PORT="not-a-port")
    for secret in (*LIVE_CREDENTIALS, "AUTH_ENDPOINT", "SEARCH_API_ENDPOINT"):
        if secret in env:
            raise AssertionError(f"demo environment unexpectedly contains {secret}")
    with tempfile.TemporaryDirectory(prefix="ats-mcp-demo-") as cwd:
        await _session_checks(command, args, env, cwd)


async def live_without_credentials_exits(command: str, args: list[str]) -> None:
    env = base_env()
    env.pop("ATS_MCP_DEMO", None)
    with tempfile.TemporaryDirectory(prefix="ats-mcp-live-") as cwd:
        proc = subprocess.run(
            [command, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    if proc.returncode == 0:
        raise AssertionError(
            "live mode exited 0 with no credentials.\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    combined = proc.stderr + proc.stdout
    for name in (*LIVE_CREDENTIALS, "ATS_MCP_DEMO"):
        if name not in combined:
            raise AssertionError(
                f"live-mode error did not mention {name}.\nstderr:\n{proc.stderr}"
            )


async def live_mode_does_not_return_demo(command: str, args: list[str]) -> None:
    """Dummy credentials must take the live path and fail the API call, not the canned path."""
    env = base_env(
        CLIENT_ID="smoke-client",
        CLIENT_SHORTCODE="smoke",
        CLIENT_SECRET="smoke-secret",
        AUTH_ENDPOINT="http://127.0.0.1:9/oauth/token",
        SEARCH_API_ENDPOINT="http://127.0.0.1:9/search",
    )
    with tempfile.TemporaryDirectory(prefix="ats-mcp-live-call-") as cwd:
        params = StdioServerParameters(command=command, args=args, env=env, cwd=cwd)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                names = {tool.name for tool in listed.tools}
                if names != LIVE_TOOLS:
                    raise AssertionError(f"live tools/list returned {sorted(names)}")
                if "check_price_beat" in names or "issue_price_beat_coupon" in names:
                    raise AssertionError(f"Price Beat tools registered without ENABLE_PRICE_BEAT: {sorted(names)}")
                result = await session.call_tool("search", {"query": "shoes"})
                if not result.isError:
                    body = _text(result)
                    if '"demo": true' in body.lower() or '"demo":true' in body.lower():
                        raise AssertionError(f"live mode returned a demo payload: {body}")
                    raise AssertionError(f"live mode returned a successful payload: {body}")


def invalid_transport_exits(command: str, args: list[str]) -> None:
    env = base_env(ATS_MCP_DEMO="1", MCP_TRANSPORT="websocket")
    with tempfile.TemporaryDirectory(prefix="ats-mcp-transport-") as cwd:
        proc = subprocess.run(
            [command, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    if proc.returncode == 0 or "MCP_TRANSPORT" not in proc.stderr:
        raise AssertionError(
            f"invalid transport did not fail clearly (code {proc.returncode}).\n{proc.stderr}"
        )


def _http_listens(command: str, args: list[str], transport: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    env = base_env(
        ATS_MCP_DEMO="1",
        MCP_TRANSPORT=transport,
        HOST="127.0.0.1",
        PORT=str(port),
    )
    with tempfile.TemporaryDirectory(prefix=f"ats-mcp-{transport}-") as cwd:
        proc = subprocess.Popen(
            [command, *args],
            cwd=cwd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.time() + 20
            while time.time() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read() if proc.stderr else ""
                    raise AssertionError(f"{transport} demo process exited early ({proc.returncode}): {err}")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise AssertionError(f"{transport} demo did not listen on 127.0.0.1:{port}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


def sse_demo_listens_and_bad_port_fails(command: str, args: list[str]) -> None:
    _http_listens(command, args, "sse")
    bad = base_env(ATS_MCP_DEMO="1", MCP_TRANSPORT="sse", PORT="not-a-port")
    with tempfile.TemporaryDirectory(prefix="ats-mcp-sse-port-") as cwd:
        proc = subprocess.run(
            [command, *args],
            cwd=cwd,
            env=bad,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    if proc.returncode == 0 or "PORT" not in proc.stderr:
        raise AssertionError(
            f"SSE did not reject a non-integer PORT (code {proc.returncode}).\n{proc.stderr}"
        )


def streamable_bearer_rejects_missing_token(command: str, args: list[str]) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = base_env(
        ATS_MCP_DEMO="1",
        MCP_TRANSPORT="streamable-http",
        HOST="127.0.0.1",
        PORT=str(port),
        MCP_INBOUND_BEARER_TOKEN="demo-token",
    )
    url = f"http://127.0.0.1:{port}/mcp"
    with tempfile.TemporaryDirectory(prefix="ats-mcp-bearer-") as cwd:
        proc = subprocess.Popen(
            [command, *args],
            cwd=cwd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.time() + 20
            while time.time() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read() if proc.stderr else ""
                    raise AssertionError(f"bearer demo exited early ({proc.returncode}): {err}")
                try:
                    urllib.request.urlopen(url, timeout=0.5)
                except urllib.error.HTTPError as exc:
                    if exc.code == 401:
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise AssertionError("streamable HTTP did not return 401 without a bearer token")
            request = urllib.request.Request(url, headers={"Authorization": "Bearer demo-token"})
            try:
                urllib.request.urlopen(request, timeout=2)
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    raise AssertionError("valid bearer token was rejected")
            except OSError as exc:
                raise AssertionError(f"authed streamable HTTP request failed: {exc}") from exc
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


def docker_demo() -> None:
    if shutil.which("docker") is None:
        print("docker binary not found; skipped image build")
        return
    info = subprocess.run(
        ["docker", "info"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if info.returncode != 0:
        print("docker daemon not available; skipped image build")
        return

    image = "particular-audience-ats-mcp:smoke"
    print("docker build (no secrets in the build)...")
    subprocess.run(
        ["docker", "build", "-t", image, str(ROOT)],
        cwd=ROOT,
        check=True,
    )
    identity = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "id", image],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    if "uid=10001" not in identity.stdout:
        raise AssertionError(f"container is not running as uid 10001: {identity.stdout!r}")

    print("docker run demo tools/list...")
    docker_env = base_env()
    if os.environ.get("DOCKER_HOST"):
        docker_env["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
    with tempfile.TemporaryDirectory(prefix="ats-mcp-docker-") as cwd:
        asyncio.run(
            _session_checks(
                "docker",
                [
                    "run",
                    "-i",
                    "--rm",
                    "-e",
                    "ATS_MCP_DEMO=1",
                    "-e",
                    "PORT=not-a-port",
                    image,
                ],
                docker_env,
                cwd,
            )
        )
    print("docker demo run ok")


def main() -> None:
    assert_packaging()
    entry = require_entry_point()
    commands = [
        ("console script", entry, []),
        ("module file", sys.executable, [str(SERVER_FILE)]),
    ]
    for label, command, args in commands:
        print(f"demo tools/list via {label}...")
        asyncio.run(demo_lists_tools(command, args))
        print(f"live mode without credentials via {label}...")
        asyncio.run(live_without_credentials_exits(command, args))
        print(f"live mode does not return canned results via {label}...")
        asyncio.run(live_mode_does_not_return_demo(command, args))
        print(f"transport and SSE checks via {label}...")
        invalid_transport_exits(command, args)
        sse_demo_listens_and_bad_port_fails(command, args)
        _http_listens(command, args, "streamable-http")
        streamable_bearer_rejects_missing_token(command, args)
    docker_demo()
    print("smoke ok: demo mode listed the search tools and check_price_beat with no credentials")


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired as exc:
        print(f"timed out: {exc}", file=sys.stderr)
        sys.exit(1)
    except AssertionError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
