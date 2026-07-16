"""Tests for the north-bound MCP stdio server (``meta-mcp serve``).

Unit tests exercise name mapping/sanitization, the ``find_tools`` meta tool,
and unknown-tool handling against a fake meta server. The integration test
spawns the real ``meta-mcp serve`` process and drives it with the MCP SDK
client end to end -- proving a client can list and call child tools with no
Qdrant/Docker running (resilient init).
"""

import asyncio
import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

import pytest

from meta_mcp.config.models import Tool
from meta_mcp.server.mcp_stdio import (
    FIND_TOOLS_NAME,
    MCPStdioServer,
    public_tool_name,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STUB_CHILD = Path(__file__).resolve().parent / "fixtures" / "stub_child_server.py"


def _free_port() -> int:
    """Reserve an unused localhost TCP port, then release it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_is_listening(port: int) -> bool:
    """Return True if something is accepting connections on localhost:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _tool(
    server: str,
    name: str,
    description: str = "desc",
    parameters: dict[str, Any] | None = None,
) -> Tool:
    return Tool(
        id=f"{server}.{name}",
        name=name,
        server_name=server,
        description=description,
        parameters=parameters or {},
    )


class FakeMetaServer:
    """Minimal stand-in for MetaMCPServer used by the unit tests."""

    def __init__(self, tools: list[Tool], selected: list[Tool] | None = None) -> None:
        self._tools = tools
        self._selected = selected if selected is not None else tools
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[Tool]:
        return self._tools

    async def select_tools_for_context(
        self, query: str, context: dict[str, Any] | None = None
    ) -> list[Tool]:
        return self._selected

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict:
        self.calls.append((tool_name, arguments))
        return {"ok": True, "tool": tool_name, "arguments": arguments}


# --------------------------------------------------------------------------
# Unit tests: name mapping / sanitization
# --------------------------------------------------------------------------


def test_public_tool_name_basic() -> None:
    assert public_tool_name("stub", "echo") == "stub__echo"


def test_public_tool_name_sanitizes_illegal_chars() -> None:
    # Dots, slashes and spaces are all outside [a-zA-Z0-9_-] -> replaced with "-".
    assert (
        public_tool_name("file.system", "read/write file")
        == "file-system__read-write-file"
    )


def test_public_tool_name_matches_mcp_regex() -> None:
    import re

    name = public_tool_name("weird name!", "do@thing#now")
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name)


def test_public_tool_name_truncates_to_64() -> None:
    name = public_tool_name("s" * 40, "t" * 40)
    assert len(name) == 64


# --------------------------------------------------------------------------
# Unit tests: list_tools / find_tools / call_tool
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_tools_puts_find_tools_first_and_namespaces_children() -> None:
    meta = FakeMetaServer([_tool("stub", "echo")])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    tools = await server.handle_list_tools()

    assert tools[0].name == FIND_TOOLS_NAME
    names = [t.name for t in tools]
    assert "stub__echo" in names


@pytest.mark.asyncio
async def test_list_tools_defaults_empty_input_schema() -> None:
    meta = FakeMetaServer([_tool("stub", "echo", parameters={})])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    tools = await server.handle_list_tools()
    child = next(t for t in tools if t.name == "stub__echo")
    assert child.inputSchema == {"type": "object", "properties": {}}


@pytest.mark.asyncio
async def test_find_tools_schema() -> None:
    meta = FakeMetaServer([])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    find = (await server.handle_list_tools())[0]
    schema = find.inputSchema
    assert schema["type"] == "object"
    assert schema["properties"]["query"]["type"] == "string"
    assert schema["properties"]["max_results"]["type"] == "integer"
    assert schema["required"] == ["query"]


@pytest.mark.asyncio
async def test_call_tool_reverse_maps_public_name_to_internal_id() -> None:
    meta = FakeMetaServer([_tool("stub", "echo")])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    result = await server.handle_call_tool("stub__echo", {"message": "hi"})

    assert meta.calls == [("stub.echo", {"message": "hi"})]
    payload = json.loads(result[0].text)
    assert payload["tool"] == "stub.echo"
    assert payload["arguments"] == {"message": "hi"}


@pytest.mark.asyncio
async def test_call_tool_unknown_name_raises() -> None:
    meta = FakeMetaServer([_tool("stub", "echo")])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Unknown tool"):
        await server.handle_call_tool("does__not_exist", {})


@pytest.mark.asyncio
async def test_find_tools_returns_namespaced_selection() -> None:
    selected = [_tool("stub", "echo", description="Echo it")]
    meta = FakeMetaServer(selected, selected=selected)
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    result = await server.handle_call_tool("find_tools", {"query": "echo something"})
    payload = json.loads(result[0].text)
    assert payload == [
        {"name": "stub__echo", "description": "Echo it", "server": "stub"}
    ]


@pytest.mark.asyncio
async def test_find_tools_respects_max_results() -> None:
    tools = [_tool("srv", f"tool{i}") for i in range(5)]
    meta = FakeMetaServer(tools, selected=tools)
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    result = await server.handle_call_tool(
        "find_tools", {"query": "x", "max_results": 2}
    )
    payload = json.loads(result[0].text)
    assert len(payload) == 2


@pytest.mark.asyncio
async def test_find_tools_requires_query() -> None:
    meta = FakeMetaServer([])
    server = MCPStdioServer(meta)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="query"):
        await server.handle_call_tool("find_tools", {})


# --------------------------------------------------------------------------
# End-to-end integration test: real `meta-mcp serve` over stdio
# --------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.asyncio
async def test_serve_stdio_end_to_end(tmp_path: Path) -> None:
    """Spawn `meta-mcp serve` and drive it with the MCP SDK client.

    Must pass with no Qdrant/Docker running: resilient init keeps the server
    up and exposes the stub child's tools.

    The config deliberately enables the web UI: `serve` must force it off
    (Gradio's launch() prints to stdout and would corrupt the JSON-RPC
    channel), so the session must still initialize cleanly and nothing may be
    listening on the configured web-UI port.
    """
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    web_ui_port = _free_port()
    assert not _port_is_listening(web_ui_port)

    config_yaml = tmp_path / "config.yaml"
    config_yaml.write_text(
        "server:\n"
        "  name: test-meta-mcp\n"
        "web_ui:\n"
        "  enabled: true\n"
        f"  port: {web_ui_port}\n"
        "logging:\n"
        "  file: null\n"
        "  console: true\n"
    )

    mcp_json = tmp_path / "mcp-servers.json"
    mcp_json.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "stub": {
                        "command": sys.executable,
                        "args": [str(STUB_CHILD)],
                    }
                }
            }
        )
    )

    params = StdioServerParameters(
        command="uv",
        args=[
            "run",
            "meta-mcp",
            "serve",
            "--no-setup",
            "--config",
            str(config_yaml),
            "--mcp-servers-json",
            str(mcp_json),
        ],
        env={**os.environ},
        cwd=str(PROJECT_ROOT),
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            # A clean initialize proves stdout was not corrupted by Gradio.
            init_result = await asyncio.wait_for(session.initialize(), timeout=90)
            assert init_result.serverInfo.name == "meta-mcp"

            # Web UI must be force-disabled on the serve path even though the
            # config enabled it -- nothing should be bound to its port.
            assert not _port_is_listening(web_ui_port)

            listed = await asyncio.wait_for(session.list_tools(), timeout=30)
            names = [t.name for t in listed.tools]
            assert names[0] == "find_tools"
            assert "stub__echo" in names

            call_result = await asyncio.wait_for(
                session.call_tool("stub__echo", {"message": "hello-e2e"}),
                timeout=30,
            )
            assert call_result.isError is False
            # The text is json.dumps() of meta_server.call_tool()'s raw dict,
            # which is the child's MCP tools/call result echoing our arguments.
            child_result = json.loads(call_result.content[0].text)
            inner = json.loads(child_result["content"][0]["text"])
            assert inner == {"message": "hello-e2e"}

            # find_tools through the SDK client returns a JSON list of
            # {name, description, server}; the stub child's echo tool must be
            # present (via vector selection or the unranked fallback).
            find_result = await asyncio.wait_for(
                session.call_tool("find_tools", {"query": "echo a message back"}),
                timeout=30,
            )
            assert find_result.isError is False
            selection = json.loads(find_result.content[0].text)
            assert isinstance(selection, list)
            selection_names = {entry["name"] for entry in selection}
            assert "stub__echo" in selection_names
