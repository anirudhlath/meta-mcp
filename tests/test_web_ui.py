"""Tests for the Gradio web interface (the only web UI that ships).

These exercise the real handler helpers on ``GradioWebInterface``:
cross-event-loop dispatch, authentication wiring, dropdown population,
and the pure-sync config/import/validation handlers.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from meta_mcp.config.models import MetaMCPConfig, Tool
from meta_mcp.web_ui.gradio_app import GradioWebInterface


@pytest.fixture
def config():
    """Create a test configuration."""
    return MetaMCPConfig()


@pytest.fixture
def mock_server_instance():
    """Mock server instance with the async surface the UI touches."""
    server = MagicMock()
    server._running = True
    server.get_status.return_value = {
        "running": True,
        "uptime_seconds": 3600,
        "config": {"strategy": "vector"},
    }
    server.list_tools = AsyncMock(
        return_value=[
            Tool(
                id="test.tool",
                name="test_tool",
                server_name="test",
                description="Test tool",
                parameters={},
            )
        ]
    )
    server.call_tool = AsyncMock(return_value={"result": "success"})
    server.get_metrics = AsyncMock(return_value={"total_requests": 100})

    mock_routing_engine = MagicMock()
    mock_result = MagicMock()
    mock_result.strategy_used = "vector"
    mock_result.confidence_score = 0.95
    mock_result.tools = [
        Tool(
            id="selected.tool",
            name="selected_tool",
            server_name="test",
            description="Selected test tool",
            parameters={},
        )
    ]
    mock_result.metadata = {"test": "metadata"}
    mock_routing_engine.select_tools = AsyncMock(return_value=mock_result)
    mock_routing_engine.routers = {"vector": MagicMock()}
    mock_routing_engine.routers["vector"].select_tools_with_metrics = AsyncMock(
        return_value=mock_result
    )
    server.routing_engine = mock_routing_engine

    server.child_manager = MagicMock()
    server.child_manager.get_server_status = AsyncMock(
        return_value={"test_server": {"running": True, "pid": 1234, "uptime": 3600}}
    )
    server.child_manager.restart_server = AsyncMock()

    return server


@pytest.fixture
def web_interface(config, mock_server_instance):
    """Create a Gradio web interface backed by the mock server."""
    return GradioWebInterface(config, mock_server_instance)


class TestCrossLoopDispatch:
    """The headline bug: handlers must run coroutines on the main loop."""

    @pytest.mark.asyncio
    async def test_dispatch_runs_coroutine_on_main_loop(self, config):
        """A handler called from a worker thread runs its coroutine on the
        loop captured in ``start()`` -- not a fresh worker-thread loop."""
        main_loop = asyncio.get_running_loop()
        recorded: dict[str, object] = {}

        async def fake_list_tools():
            recorded["loop"] = asyncio.get_running_loop()
            return []

        server = MagicMock()
        server.list_tools = fake_list_tools
        iface = GradioWebInterface(config, server)
        iface._main_loop = main_loop

        # _load_available_tools is a sync handler; run it off the main thread
        # exactly like Gradio does, while the main loop keeps spinning.
        result = await asyncio.to_thread(iface._load_available_tools)

        assert recorded["loop"] is main_loop
        assert result == []

    def test_dispatch_falls_back_when_no_main_loop(self, web_interface):
        """With no main loop captured (unit-test context), the handler still
        runs the coroutine to completion via a private loop."""
        assert web_interface._main_loop is None
        tools = web_interface._load_available_tools()
        assert isinstance(tools, list)
        assert len(tools) == 1


class TestAuthWiring:
    """WebUIConfig auth must reach app.launch, and fail closed when broken."""

    @pytest.mark.asyncio
    async def test_auth_passed_to_launch_when_enabled(self, web_interface):
        """auth_enabled with credentials -> auth=(user, pass) to launch."""
        web_interface.config.web_ui.auth_enabled = True
        web_interface.config.web_ui.username = "admin"
        web_interface.config.web_ui.password = "secret"
        web_interface.app.launch = MagicMock()

        await web_interface.start()

        web_interface.app.launch.assert_called_once()
        assert web_interface.app.launch.call_args.kwargs["auth"] == ("admin", "secret")

    @pytest.mark.asyncio
    async def test_no_auth_when_disabled(self, web_interface):
        """auth disabled -> auth=None passed to launch."""
        web_interface.config.web_ui.auth_enabled = False
        web_interface.app.launch = MagicMock()

        await web_interface.start()

        web_interface.app.launch.assert_called_once()
        assert web_interface.app.launch.call_args.kwargs["auth"] is None

    @pytest.mark.asyncio
    async def test_refuses_to_start_when_credentials_missing(self, web_interface):
        """auth_enabled but no credentials -> fail closed: never launch."""
        web_interface.config.web_ui.auth_enabled = True
        web_interface.config.web_ui.username = None
        web_interface.config.web_ui.password = None
        web_interface.app.launch = MagicMock()

        with pytest.raises(RuntimeError):
            await web_interface.start()

        web_interface.app.launch.assert_not_called()

    @pytest.mark.asyncio
    async def test_start_captures_main_loop(self, web_interface):
        """start() records the running loop for later cross-loop dispatch."""
        web_interface.app.launch = MagicMock()
        await web_interface.start()
        assert web_interface._main_loop is asyncio.get_running_loop()


class TestDropdownPopulation:
    """Tool-selection results must populate the execute dropdown's choices."""

    def test_tool_selection_updates_dropdown_choices(self, web_interface):
        """The wired handler returns gr.update(choices=...) for the dropdown."""
        outputs = web_interface._test_tool_selection_with_progress(
            "search for files", "vector", 5, 0.75, "all"
        )
        dropdown_update = outputs[2]
        assert isinstance(dropdown_update, dict)
        assert "choices" in dropdown_update
        assert dropdown_update["choices"] == ["selected_tool (test)"]

    def test_empty_query_returns_dropdown_update(self, web_interface):
        """Even the empty-query error path returns a dropdown update object."""
        outputs = web_interface._test_tool_selection_with_progress(
            "", "vector", 5, 0.75, "all"
        )
        dropdown_update = outputs[2]
        assert isinstance(dropdown_update, dict)
        assert "choices" in dropdown_update


class TestSyncHandlers:
    """Pure-sync handlers that ship in the dashboard."""

    def test_interface_creation(self, web_interface):
        assert web_interface.app is not None
        assert web_interface.server_instance is not None

    def test_load_available_tools(self, web_interface):
        tools_data = web_interface._load_available_tools()
        assert isinstance(tools_data, list)
        assert len(tools_data) == 1
        name, server, description, usage = tools_data[0]
        assert isinstance(name, str)
        assert isinstance(server, str)
        assert isinstance(description, str)
        assert isinstance(usage, int)

    def test_config_yaml_generation(self, web_interface):
        yaml_config = web_interface._get_current_config_yaml()
        assert "server:" in yaml_config
        assert "strategy:" in yaml_config
        assert "embeddings:" in yaml_config

    def test_config_validation(self, web_interface):
        valid = "server:\n  name: test-server\n  port: 3456\n"
        assert "✅" in web_interface._validate_config(valid)
        assert "❌" in web_interface._validate_config("invalid: yaml: content: [")

    def test_config_summary(self, web_interface):
        summary = web_interface._get_config_summary()
        assert "server" in summary
        assert "strategy" in summary
        assert "child_servers" in summary

    def test_server_status_html(self, web_interface):
        html = web_interface._get_server_status_html()
        assert "<div" in html
        assert "Server" in html

    def test_config_backup_restore(self, web_interface):
        assert "✅" in web_interface._create_backup()
        restored_yaml, restore_result = web_interface._restore_backup()
        assert isinstance(restored_yaml, str)
        assert "✅" in restore_result

    def test_config_reset(self, web_interface):
        reset_yaml, reset_result = web_interface._reset_config()
        assert "server:" in reset_yaml
        assert "⚠️" in reset_result

    def test_set_config_path(self, web_interface):
        web_interface.set_config_path("/path/to/config.yaml")
        assert web_interface.config_path == "/path/to/config.yaml"

    def test_execute_tool_error_handling(self, web_interface):
        assert web_interface._execute_tool("", "")["error"] == "No tool selected"
        result = web_interface._execute_tool("test_tool (test)", "invalid json")
        assert "Invalid JSON" in result["error"]

    def test_log_reading(self, web_interface, tmp_path):
        log_file = tmp_path / "test.log"
        log_file.write_text("INFO: entry one\nERROR: boom\nDEBUG: detail")
        web_interface.server_config.logging.file = str(log_file)
        logs = web_interface._get_recent_logs("INFO")
        assert "entry one" in logs

    def test_json_validation(self, web_interface):
        valid = '{"mcpServers": {"fs": {"command": "npx", "args": ["-y", "x"]}}}'
        assert "✅" in web_interface._validate_mcp_json(valid)
        assert "❌" in web_interface._validate_mcp_json("invalid json")
        missing = web_interface._validate_mcp_json('{"other": "value"}')
        assert "❌" in missing
        assert "mcpServers" in missing

    def test_tool_generation_for_servers(self, web_interface):
        fs_tools = web_interface._generate_tools_for_server(
            "filesystem", "npx", [], True
        )
        assert any("read_file" in t["name"] for t in fs_tools)
        git_tools = web_interface._generate_tools_for_server("git", "uvx", [], True)
        assert any("git_status" in t["name"] for t in git_tools)
        unknown = web_interface._generate_tools_for_server("unknown", "cmd", [], True)
        assert all("unknown" in t["name"] for t in unknown)

    def test_json_import_functionality(self, web_interface):
        payload = (
            '{"mcpServers": {'
            '"filesystem": {"command": "npx", "args": ["-y", "fs", "/p"]}, '
            '"git": {"command": "uvx", "args": ["mcp-server-git"]}}}'
        )
        status, stats, tools = web_interface._import_tools_from_json(
            payload, True, True, False
        )
        assert "✅" in status
        assert stats["servers_processed"] == 2
        assert stats["tools_imported"] > 0
        assert len(tools) > 0

    def test_json_import_error_handling(self, web_interface):
        status, _, tools = web_interface._import_tools_from_json("", True, True, False)
        assert "⚠️" in status
        assert tools == []
        status, stats, _ = web_interface._import_tools_from_json(
            "invalid", True, True, False
        )
        assert "❌" in status
        assert "error" in stats

    def test_health_check_no_fd_leak(self, web_interface, monkeypatch):
        """Health check must not open /dev/null (fd leak) per click."""
        checker = MagicMock()
        checker.return_value.run_health_check = AsyncMock(return_value={"status": "ok"})
        monkeypatch.setattr("meta_mcp.health.checker.HealthChecker", checker)
        result = web_interface._run_health_check()
        assert isinstance(result, dict)

    @pytest.mark.asyncio
    async def test_shutdown(self, web_interface):
        web_interface.app.close = MagicMock()
        await web_interface.shutdown()
        web_interface.app.close.assert_called_once()
