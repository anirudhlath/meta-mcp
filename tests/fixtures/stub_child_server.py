"""Minimal MCP child-server stub for tests.

Speaks the line-framed JSON-RPC-over-stdio protocol that
``meta_mcp.child_servers.client.ChildServerClient`` drives:

- ``initialize``                -> reply with protocolVersion "2024-11-05"
- ``notifications/initialized`` -> notification, no reply
- ``tools/list``                -> one ``echo`` tool with a simple schema
- ``tools/call`` (echo)         -> echoes the arguments back as text content
- ``resources/list``            -> empty list (the real client probes this too)

Any other request (a message carrying an ``id``) gets a JSON-RPC
method-not-found error so the client never blocks waiting for a reply.
"""

import asyncio
import json
import sys
from typing import Any

PROTOCOL_VERSION = "2024-11-05"


def _response(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    """Build a response for an incoming JSON-RPC message (or None for notifications)."""
    method = message.get("method")
    req_id = message.get("id")

    # Notifications carry no id and expect no reply.
    if req_id is None:
        return None

    if method == "initialize":
        return _response(
            req_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stub", "version": "0.0.1"},
            },
        )

    if method == "tools/list":
        return _response(
            req_id,
            {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo the provided arguments back to the caller.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"message": {"type": "string"}},
                            "required": ["message"],
                        },
                    }
                ]
            },
        )

    if method == "tools/call":
        arguments = (message.get("params") or {}).get("arguments", {})
        return _response(
            req_id,
            {
                "content": [{"type": "text", "text": json.dumps(arguments)}],
                "isError": False,
            },
        )

    if method == "resources/list":
        return _response(req_id, {"resources": []})

    return _error(req_id, -32601, f"Method not found: {method}")


async def main() -> None:
    loop = asyncio.get_event_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)

    while True:
        line = await reader.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue
        try:
            message = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        response = handle_message(message)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
