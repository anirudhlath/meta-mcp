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

Two env vars drive robustness-test variants:

- ``STUB_STDERR_BYTES``: before answering each ``tools/call``, write this many
  bytes to stderr (newline framed). With no drain on the parent side the child
  blocks on a full stderr pipe once past ~64KB and never replies -- the exact
  deadlock the drain task must prevent.
- ``STUB_FAIL_HANDSHAKE=1``: answer ``initialize`` with a JSON-RPC error yet
  keep running, so the parent's handshake raises while the process stays alive
  -- exercising the "no orphan on failed init" teardown.
"""

import asyncio
import json
import os
import sys
from typing import Any

PROTOCOL_VERSION = "2024-11-05"

STDERR_SPEW_BYTES = int(os.environ.get("STUB_STDERR_BYTES", "0"))
FAIL_HANDSHAKE = os.environ.get("STUB_FAIL_HANDSHAKE") == "1"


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
        if FAIL_HANDSHAKE:
            return _error(req_id, -32000, "handshake refused by stub")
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


def _spew_stderr(total_bytes: int) -> None:
    """Flood stderr with newline-framed noise to fill the pipe buffer."""
    chunk = ("x" * 99 + "\n").encode("utf-8")  # 100 bytes per line
    written = 0
    while written < total_bytes:
        sys.stderr.buffer.write(chunk)
        written += len(chunk)
    sys.stderr.buffer.flush()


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
        # Spew stderr while "serving" a tool call to reproduce the pipe-buffer
        # deadlock when the parent fails to drain it.
        if message.get("method") == "tools/call" and STDERR_SPEW_BYTES > 0:
            _spew_stderr(STDERR_SPEW_BYTES)
        response = handle_message(message)
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
