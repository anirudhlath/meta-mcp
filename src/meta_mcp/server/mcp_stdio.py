"""North-bound MCP stdio server.

Exposes a :class:`~meta_mcp.server.meta_server.MetaMCPServer` over the MCP
protocol via stdio so that MCP clients (Claude Desktop / Claude Code) can
connect to ``meta-mcp serve``.

Child tools are published under a sanitized ``{server}__{tool}`` namespace, and
a built-in ``find_tools`` meta tool surfaces the intelligent tool-selection
feature to any client.
"""

import json
import re
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from ..utils.logging import get_logger
from .meta_server import MetaMCPServer

FIND_TOOLS_NAME = "find_tools"
FIND_TOOLS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Natural-language description of the task to find tools for.",
        },
        "max_results": {
            "type": "integer",
            "description": "Maximum number of matching tools to return.",
        },
    },
    "required": ["query"],
}

MAX_TOOL_NAME_LENGTH = 64
_INVALID_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_-]")


def public_tool_name(server_name: str, tool_name: str) -> str:
    """Build the public MCP tool name for a child tool.

    Joins the child server and tool names with ``__``, replaces any character
    outside ``[a-zA-Z0-9_-]`` with ``-``, and truncates to 64 characters so the
    result always matches the MCP tool-name regex ``^[a-zA-Z0-9_-]{1,64}$``.
    """
    raw = f"{server_name}__{tool_name}"
    sanitized = _INVALID_NAME_CHARS.sub("-", raw)
    return sanitized[:MAX_TOOL_NAME_LENGTH]


class MCPStdioServer:
    """Serve a :class:`MetaMCPServer` over the MCP stdio protocol."""

    def __init__(self, meta_server: MetaMCPServer) -> None:
        self.meta_server = meta_server
        self.logger = get_logger(__name__)
        self.server: Server = Server("meta-mcp")
        self._register_handlers()

    def _register_handlers(self) -> None:
        @self.server.list_tools()
        async def _list_tools() -> list[types.Tool]:
            return await self.handle_list_tools()

        @self.server.call_tool()
        async def _call_tool(
            name: str, arguments: dict[str, Any]
        ) -> list[types.TextContent]:
            return await self.handle_call_tool(name, arguments)

    async def handle_list_tools(self) -> list[types.Tool]:
        """List the ``find_tools`` meta tool (first) plus every child tool."""
        tools: list[types.Tool] = [
            types.Tool(
                name=FIND_TOOLS_NAME,
                description=(
                    "Find the most relevant tools for a task using intelligent "
                    "selection (vector/LLM/RAG). Returns namespaced tool names "
                    "you can then call directly."
                ),
                inputSchema=FIND_TOOLS_SCHEMA,
            )
        ]

        for tool in await self.meta_server.list_tools():
            tools.append(
                types.Tool(
                    name=public_tool_name(tool.server_name, tool.name),
                    description=tool.description,
                    inputSchema=tool.parameters or {"type": "object", "properties": {}},
                )
            )

        return tools

    async def handle_call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> list[types.TextContent]:
        """Dispatch a public tool name to ``find_tools`` or a child server."""
        if name == FIND_TOOLS_NAME:
            found = await self._run_find_tools(arguments)
            return [types.TextContent(type="text", text=json.dumps(found, default=str))]

        internal_id = await self._resolve_internal_id(name)
        if internal_id is None:
            raise ValueError(f"Unknown tool: {name!r}")

        result = await self.meta_server.call_tool(internal_id, arguments)
        return [types.TextContent(type="text", text=json.dumps(result, default=str))]

    async def _resolve_internal_id(self, public_name: str) -> str | None:
        """Reverse-map a public ``server__tool`` name to the internal ``server.tool`` id."""
        for tool in await self.meta_server.list_tools():
            if public_tool_name(tool.server_name, tool.name) == public_name:
                return tool.id
        return None

    async def _run_find_tools(self, arguments: dict[str, Any]) -> list[dict[str, str]]:
        """Run intelligent tool selection and return namespaced tool summaries."""
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("find_tools requires a non-empty 'query' string")

        selected = await self.meta_server.select_tools_for_context(query)

        max_results = arguments.get("max_results")
        if isinstance(max_results, int) and max_results >= 0:
            selected = selected[:max_results]

        return [
            {
                "name": public_tool_name(tool.server_name, tool.name),
                "description": tool.description,
                "server": tool.server_name,
            }
            for tool in selected
        ]

    async def run(self) -> None:
        """Run the stdio JSON-RPC loop until the client disconnects."""
        async with stdio_server() as (read, write):
            await self.server.run(
                read, write, self.server.create_initialization_options()
            )
