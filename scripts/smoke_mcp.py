#!/usr/bin/env python3
"""Prove demo mode speaks MCP and lists the three search tools with no credentials.

Also checks that live mode still refuses to import when those credentials are
missing, that an unknown MCP_TRANSPORT fails clearly, and that SSE binds only
when selected. If Docker is on PATH and the daemon responds, build the image
and repeat the demo handshake inside the container.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = ("search", "filtered_search", "sorted_search")
EXPECTED_RESOURCES = (
    "resource://search/docs",
    "resource://search/response-schema",
    "resource://search/examples",
)
IMAGE = "particular-audience-ats-mcp:smoke"


class SmokeFailure(AssertionError):
    pass


def base_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "PYTHONUNBUFFERED": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.environ.get("VIRTUAL_ENV"):
        env["VIRTUAL_ENV"] = os.environ["VIRTUAL_ENV"]
    return env


def _drain(stream, sink: queue.Queue) -> None:
    try:
        for line in stream:
            sink.put(line)
    finally:
        sink.put(None)


class JsonRpcProcess:
    def __init__(self, args: list[str], env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            args,
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.stdout_q: queue.Queue = queue.Queue()
        self.stderr_lines: list[str] = []
        self._stderr_q: queue.Queue = queue.Queue()
        self._threads = [
            threading.Thread(target=_drain, args=(self.proc.stdout, self.stdout_q), daemon=True),
            threading.Thread(target=_drain, args=(self.proc.stderr, self._stderr_q), daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        self._stderr_thread = threading.Thread(target=self._collect_stderr, daemon=True)
        self._stderr_thread.start()

    def _collect_stderr(self) -> None:
        while True:
            line = self._stderr_q.get()
            if line is None:
                return
            self.stderr_lines.append(line)

    def request(self, message: dict, timeout: float = 20) -> dict:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        wanted = message.get("id")
        deadline = time.time() + timeout
        seen: list[str] = []
        while time.time() < deadline:
            remaining = max(0.1, deadline - time.time())
            try:
                line = self.stdout_q.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                break
            seen.append(line)
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SmokeFailure(f"non-JSON stdout: {line!r}") from exc
            if wanted is None or payload.get("id") == wanted:
                return payload
        stderr = "".join(self.stderr_lines)
        raise SmokeFailure(
            f"No JSON-RPC response for id={wanted}. stdout={seen!r} stderr={stderr!r}"
        )

    def notify(self, message: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def close(self) -> str:
        if self.proc.stdin and not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self._stderr_thread.join(timeout=2)
        return "".join(self.stderr_lines)


def handshake(args: list[str], env: dict[str, str]) -> None:
    client = JsonRpcProcess(args, env)
    try:
        init = client.request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "ats-smoke", "version": "0.2.0"},
                },
            }
        )
        if "error" in init:
            raise SmokeFailure(f"initialize failed: {init}")
        client.notify({"jsonrpc": "2.0", "method": "notifications/initialized"})

        listed = client.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = listed.get("result", {}).get("tools", [])
        names = tuple(tool.get("name") for tool in tools)
        if names != EXPECTED_TOOLS and set(names) != set(EXPECTED_TOOLS):
            raise SmokeFailure(f"tools/list returned {names!r}, expected {EXPECTED_TOOLS}")
        if len(names) != 3:
            raise SmokeFailure(f"expected 3 tools, got {names!r}")

        resources = client.request({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
        uris = {item.get("uri") for item in resources.get("result", {}).get("resources", [])}
        missing = [uri for uri in EXPECTED_RESOURCES if uri not in uris]
        if missing:
            raise SmokeFailure(f"resources/list missing {missing!r}; got {uris!r}")

        for req_id, name, arguments in (
            (4, "search", {"query": "blue shirt"}),
            (
                5,
                "filtered_search",
                {
                    "query": "shirt",
                    "filters": [{"field": "color", "value": "blue", "operator": "eq"}],
                },
            ),
            (
                6,
                "sorted_search",
                {
                    "query": "shirt",
                    "sort": [{"field": "price", "order": "asc", "type": "number"}],
                },
            ),
        ):
            called = client.request(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
            )
            if "error" in called or called.get("result", {}).get("isError"):
                raise SmokeFailure(f"{name} failed: {called}")
            content = called.get("result", {}).get("content") or []
            text = "\n".join(
                item.get("text", "") for item in content if isinstance(item, dict)
            )
            if "DEMO" not in text or ('"demo": true' not in text and '"demo":true' not in text):
                raise SmokeFailure(f"{name} result is not marked demo: {text[:500]}")
    finally:
        client.close()


def assert_live_mode_refuses_import() -> None:
    env = base_env()
    env["CLIENT_ID"] = ""
    env["CLIENT_SHORTCODE"] = ""
    env["CLIENT_SECRET"] = ""
    completed = subprocess.run(
        [sys.executable, "-c", "import mcp_search_server"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = completed.stderr + completed.stdout
    if completed.returncode == 0:
        raise SmokeFailure(f"live import succeeded without credentials:\n{output}")
    if "CLIENT_ID" not in output or "CLIENT_SHORTCODE" not in output or "CLIENT_SECRET" not in output:
        raise SmokeFailure(f"live import error did not name the missing variables:\n{output}")
    if "ATS_MCP_DEMO" not in output:
        raise SmokeFailure(f"live import error did not mention demo mode:\n{output}")


def assert_stdio_ignores_bad_port(command: list[str]) -> None:
    """PORT is only parsed for SSE. A junk value must not stop stdio demo mode."""
    env = base_env()
    env["ATS_MCP_DEMO"] = "1"
    env["PORT"] = "not-a-port"
    handshake(command, env)


def assert_live_call_is_not_canned(command: list[str]) -> None:
    """Credentials satisfy import. A tool call must not silently return demo data."""
    env = base_env()
    env.update(
        {
            "CLIENT_ID": "smoke-client",
            "CLIENT_SHORTCODE": "smoke",
            "CLIENT_SECRET": "smoke-secret",
            "AUTH_ENDPOINT": "http://127.0.0.1:9/token",
            "SEARCH_API_ENDPOINT": "http://127.0.0.1:9/search",
        }
    )
    client = JsonRpcProcess(command, env)
    try:
        init = client.request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "ats-smoke", "version": "0.2.0"},
                },
            }
        )
        if "error" in init:
            raise SmokeFailure(f"live initialize failed: {init}")
        client.notify({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listed = client.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool.get("name") for tool in listed.get("result", {}).get("tools", [])}
        if set(EXPECTED_TOOLS) != names:
            raise SmokeFailure(f"live tools/list returned {names!r}")
        called = client.request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "search", "arguments": {"query": "blue shirt"}},
            },
            timeout=30,
        )
        text = json.dumps(called)
        if "[DEMO]" in text or "canned Adaptive Transformer Search" in text:
            raise SmokeFailure(f"live call returned canned demo data: {text[:500]}")
        failed = "error" in called or called.get("result", {}).get("isError")
        if not failed:
            raise SmokeFailure(f"live call against a closed auth endpoint succeeded: {text[:500]}")
    finally:
        client.close()


def assert_bad_transport_fails(command: list[str]) -> None:
    env = base_env()
    env["ATS_MCP_DEMO"] = "1"
    env["MCP_TRANSPORT"] = "websocket"
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = completed.stderr + completed.stdout
    if completed.returncode == 0:
        raise SmokeFailure(f"invalid transport exited 0:\n{output}")
    if "MCP_TRANSPORT" not in output:
        raise SmokeFailure(f"invalid transport error was not explicit:\n{output}")


def assert_sse_binds() -> None:
    env = base_env()
    env.update(
        {
            "ATS_MCP_DEMO": "1",
            "MCP_TRANSPORT": "sse",
            "HOST": "127.0.0.1",
            "PORT": "18765",
            "MESSAGE_PATH": "/mcp/messages/",
        }
    )
    script = ROOT / ".venv" / "bin" / "particular-audience-ats-mcp"
    command = [str(script)] if script.exists() else [sys.executable, str(ROOT / "mcp_search_server.py")]
    proc = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            if proc.poll() is not None:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise SmokeFailure(f"SSE server exited early ({proc.returncode}): {stderr}")
            try:
                with socket.create_connection(("127.0.0.1", 18765), timeout=0.3):
                    return
            except OSError:
                time.sleep(0.2)
        stderr = ""
        if proc.stderr:
            proc.terminate()
            try:
                _, stderr = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        raise SmokeFailure(f"SSE server did not listen on 127.0.0.1:18765. stderr={stderr!r}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def server_command() -> list[str]:
    script = ROOT / ".venv" / "bin" / "particular-audience-ats-mcp"
    if not script.exists():
        raise SmokeFailure(
            f"console script missing at {script}. Install with `uv sync` so the "
            "particular-audience-ats-mcp entry point is created."
        )
    return [str(script)]


def assert_version() -> None:
    from importlib.metadata import version

    found = version("particular-audience-ats-mcp")
    if found != "0.2.0":
        raise SmokeFailure(f"distribution version is {found}, expected 0.2.0")


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(
        ["docker", "info"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    return probe.returncode == 0


def docker_checks() -> None:
    build = subprocess.run(
        ["docker", "build", "-t", IMAGE, "."],
        cwd=ROOT,
        text=True,
    )
    if build.returncode != 0:
        raise SmokeFailure("docker build failed")

    user = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "id", IMAGE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if user.returncode != 0 or "uid=10001" not in user.stdout:
        raise SmokeFailure(
            f"container is not running as uid 10001: rc={user.returncode} "
            f"stdout={user.stdout!r} stderr={user.stderr!r}"
        )

    demo_env = base_env()
    demo_env["ATS_MCP_DEMO"] = "1"
    handshake(
        ["docker", "run", "--rm", "-i", "-e", "ATS_MCP_DEMO=1", "-e", "PYTHONUNBUFFERED=1", IMAGE],
        demo_env,
    )

    live = subprocess.run(
        ["docker", "run", "--rm", IMAGE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    live_output = live.stderr + live.stdout
    if live.returncode == 0 or "CLIENT_ID" not in live_output:
        raise SmokeFailure(
            f"container without credentials did not fail clearly: rc={live.returncode} {live_output!r}"
        )
    print("docker: build, non-root, demo tools/list, and live refusal ok")


def main() -> int:
    os.chdir(ROOT)
    assert_version()
    assert_live_mode_refuses_import()
    command = server_command()
    assert_bad_transport_fails(command)
    demo_env = base_env()
    demo_env["ATS_MCP_DEMO"] = "1"
    # Credentials are intentionally absent.
    handshake(command, demo_env)
    assert_stdio_ignores_bad_port(command)
    assert_live_call_is_not_canned(command)
    assert_sse_binds()
    print(
        "python: demo tools/list, demo tool calls, live refusal, "
        "live call not canned, transport, and SSE ok"
    )

    if docker_available():
        docker_checks()
    else:
        print("docker: not available, skipped image build and demo run")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SmokeFailure as exc:
        print(f"SMOKE FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
