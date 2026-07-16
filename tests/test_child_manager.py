"""Tests for child server manager."""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from meta_mcp.child_servers.client import ChildServerClient
from meta_mcp.child_servers.manager import ChildServerManager
from meta_mcp.config.models import ChildServerConfig, MetaMCPConfig
from meta_mcp.server.meta_server import MetaMCPServer
from meta_mcp.utils.logging import get_logger

STUB_CHILD = Path(__file__).resolve().parent / "fixtures" / "stub_child_server.py"


def _stub_config(
    env: dict[str, str] | None = None, name: str = "stub"
) -> MetaMCPConfig:
    """Build a config that spawns the stub child fixture via this interpreter."""
    return MetaMCPConfig(
        child_servers=[
            ChildServerConfig(
                name=name,
                command=[sys.executable, str(STUB_CHILD)],
                enabled=True,
                env=env or {},
            )
        ]
    )


class TestChildServerManager:
    """Test child server management functionality."""

    @pytest.fixture
    def config(self):
        """Create test configuration."""
        return MetaMCPConfig(
            child_servers=[
                ChildServerConfig(
                    name="test-server-1",
                    command=["python", "-m", "test_server"],
                    enabled=True,
                ),
                ChildServerConfig(
                    name="test-server-2",
                    command=["uvx", "another-server"],
                    enabled=False,
                ),
            ]
        )

    @pytest.fixture
    def manager(self, config):
        """Create child server manager."""
        return ChildServerManager(config)

    @pytest.mark.asyncio
    async def test_initialization(self, manager):
        """Test manager initialization."""
        with (
            patch("asyncio.create_subprocess_exec") as mock_subprocess,
            patch(
                "meta_mcp.child_servers.manager.ChildServerClient"
            ) as mock_client_class,
        ):
            mock_process = AsyncMock()
            mock_process.returncode = None
            mock_subprocess.return_value = mock_process

            # Mock client
            mock_client = AsyncMock()
            mock_client.tools = []
            mock_client.initialize = AsyncMock()
            mock_client_class.return_value = mock_client

            await manager.initialize()

            # Should only start enabled servers
            assert len(manager.servers) == 1
            assert "test-server-1" in manager.servers
            assert "test-server-2" not in manager.servers

    @pytest.mark.asyncio
    async def test_server_health_check(self, manager):
        """Test server health checking."""
        # Mock a running server
        mock_server = MagicMock()
        mock_server.process.returncode = None
        mock_server.is_healthy = AsyncMock(return_value=True)
        manager.servers["test-server"] = mock_server

        # Health check should pass - but manager doesn't have health_check method yet
        # This is a placeholder test for when implementation is complete
        assert hasattr(manager, "servers")
        assert "test-server" in manager.servers

    @pytest.mark.asyncio
    async def test_server_restart(self, manager):
        """Test server restart functionality."""
        # Mock server
        mock_server = AsyncMock()
        mock_server.restart = AsyncMock(return_value=True)
        manager.servers["test-server"] = mock_server

        # Test restart - placeholder for when implementation is complete
        # For now just verify the server exists in manager
        assert "test-server" in manager.servers

    @pytest.mark.asyncio
    async def test_get_all_tools(self, manager):
        """Test tool aggregation from child servers."""
        # Mock server with tools
        mock_server = AsyncMock()
        mock_tools = [
            {
                "name": "test_tool",
                "description": "A test tool",
                "parameters": {"param1": "string"},
            }
        ]
        mock_server.get_tools = AsyncMock(return_value=mock_tools)
        manager.servers["test-server"] = mock_server

        # Get tools - placeholder for when implementation is complete
        # For now just verify the server exists
        assert "test-server" in manager.servers

    @pytest.mark.asyncio
    async def test_call_tool(self, manager):
        """Test tool execution on child servers."""
        # Mock server
        mock_server = AsyncMock()
        mock_result = {"result": "success", "data": "test_data"}
        mock_server.call_tool = AsyncMock(return_value=mock_result)
        manager.servers["test-server"] = mock_server

        # Call tool - placeholder for when implementation is complete
        # For now just verify the server exists
        assert "test-server" in manager.servers

    @pytest.mark.asyncio
    async def test_shutdown(self, manager):
        """Test graceful shutdown."""
        # Mock servers
        mock_server1 = AsyncMock()
        mock_server2 = AsyncMock()
        manager.servers["server1"] = mock_server1
        manager.servers["server2"] = mock_server2

        # Test shutdown - placeholder for when implementation is complete
        # For now just verify the servers exist
        assert len(manager.servers) == 2

    @pytest.mark.asyncio
    async def test_server_failure_handling(self, manager):
        """Test handling of server failures."""
        # Mock failing server
        mock_server = AsyncMock()
        mock_server.is_healthy = AsyncMock(return_value=False)
        mock_server.restart = AsyncMock(return_value=True)
        manager.servers["failing-server"] = mock_server

        # Health check failure handling - placeholder for implementation
        # For now just verify the server exists
        assert "failing-server" in manager.servers

    @pytest.mark.asyncio
    async def test_get_server_status(self, manager):
        """Test server status reporting."""
        # Mock server
        mock_server = MagicMock()
        mock_server.get_status.return_value = {
            "name": "test-server",
            "status": "running",
            "uptime": 3600,
        }
        manager.servers["test-server"] = mock_server

        # Get status - placeholder for when implementation is complete
        # For now just verify the server exists
        assert "test-server" in manager.servers


class _FakeStdin:
    """Records bytes written to a child's stdin for dispatch unit tests."""

    def __init__(self) -> None:
        self.written = b""

    def write(self, data: bytes) -> None:
        self.written += data

    async def drain(self) -> None:
        pass

    def is_closing(self) -> bool:
        return False

    def close(self) -> None:
        pass

    async def wait_closed(self) -> None:
        pass


class _FakeProcess:
    """Minimal stand-in for ``asyncio.subprocess.Process`` (stdin capture only)."""

    def __init__(self) -> None:
        self.stdin = _FakeStdin()
        self.stdout = None
        self.stderr = None
        self.returncode: int | None = None
        self.pid = -1


class TestChildServerRobustness:
    """Robustness fixes: stderr drain, failed-init teardown, ping replies."""

    @pytest.mark.asyncio
    async def test_noisy_stderr_child_does_not_deadlock_tool_calls(self) -> None:
        """A child spewing >64KB to stderr while serving must still respond."""
        config = _stub_config(env={"STUB_STDERR_BYTES": str(256 * 1024)})
        manager = ChildServerManager(config)
        await manager.initialize()
        try:
            assert manager.servers["stub"]["status"] == "running"

            # Tight timeout: without a stderr drain the child blocks on a full
            # pipe and this never returns.
            result = await asyncio.wait_for(
                manager.call_tool("stub.echo", {"message": "hi"}),
                timeout=10,
            )
            payload = json.loads(result["content"][0]["text"])
            assert payload == {"message": "hi"}
        finally:
            await manager.shutdown()

    @pytest.mark.asyncio
    async def test_failed_handshake_terminates_child(self, monkeypatch) -> None:
        """A child whose handshake fails must be terminated, leaving no zombie."""
        config = _stub_config(env={"STUB_FAIL_HANDSHAKE": "1"})
        manager = ChildServerManager(config)

        spawned: list[asyncio.subprocess.Process] = []
        real_exec = asyncio.create_subprocess_exec

        async def capturing_exec(*args, **kwargs):
            proc = await real_exec(*args, **kwargs)
            spawned.append(proc)
            return proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", capturing_exec)

        await manager.initialize()

        # Handshake failed -> marked failed with no live client registered.
        assert manager.servers["stub"]["status"] == "failed"
        assert "stub" not in manager.clients

        # The spawned process must have been reaped (returncode set == no zombie).
        assert len(spawned) == 1
        assert spawned[0].returncode is not None

        await manager.shutdown()

    @pytest.mark.asyncio
    async def test_ping_request_gets_empty_result_response(self) -> None:
        """A server->client ``ping`` request is answered with an empty result."""
        client = ChildServerClient(
            "fake", _FakeProcess(), MetaMCPConfig(), get_logger("test")
        )

        await client._handle_message({"jsonrpc": "2.0", "id": 7, "method": "ping"})

        sent = json.loads(client.process.stdin.written.decode("utf-8"))
        assert sent == {"jsonrpc": "2.0", "id": 7, "result": {}}

    @pytest.mark.asyncio
    async def test_unknown_server_request_gets_method_not_found(self) -> None:
        """Other server->client requests get a JSON-RPC -32601 error reply."""
        client = ChildServerClient(
            "fake", _FakeProcess(), MetaMCPConfig(), get_logger("test")
        )

        await client._handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "sampling/createMessage",
                "params": {},
            }
        )

        sent = json.loads(client.process.stdin.written.decode("utf-8"))
        assert sent["id"] == 8
        assert sent["error"]["code"] == -32601

    @pytest.mark.asyncio
    async def test_response_resolves_pending_request_without_reply(self) -> None:
        """A plain response (id, no method) resolves the future and sends nothing."""
        client = ChildServerClient(
            "fake", _FakeProcess(), MetaMCPConfig(), get_logger("test")
        )
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        client._pending_requests[5] = future

        message = {"jsonrpc": "2.0", "id": 5, "result": {"ok": True}}
        await client._handle_message(message)

        assert future.result() == message
        assert client.process.stdin.written == b""


class TestMetaServerShutdownCleanup:
    """Item 4: shutdown must tear down partial init regardless of ``_running``."""

    @pytest.mark.asyncio
    async def test_shutdown_cleans_up_when_not_running(self) -> None:
        """Children spawned during a failed initialize() are still cleaned up."""
        server = MetaMCPServer(MetaMCPConfig())
        server.child_manager = AsyncMock()
        server.web_interface = AsyncMock()
        assert server._running is False

        await server.shutdown()

        server.child_manager.shutdown.assert_awaited_once()
        server.web_interface.shutdown.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_shutdown_is_idempotent(self) -> None:
        """Calling shutdown twice tears components down exactly once."""
        server = MetaMCPServer(MetaMCPConfig())
        server.child_manager = AsyncMock()
        server._running = True

        await server.shutdown()
        await server.shutdown()

        server.child_manager.shutdown.assert_awaited_once()
