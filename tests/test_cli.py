"""Tests for CLI correctness fixes in ``meta_mcp.main`` (Task 2).

Covers:
  * the ``main_uvx()`` top-level-option shim that lets bare flags
    (``meta-mcp --config x.yaml --web-ui``) route to the ``start`` command,
  * the ``regenerate-embeddings`` command's attribute fixes
    (``child_manager``/``available_tools``, the vector router lookup, and
    ``shutdown()`` instead of the nonexistent ``cleanup()``),
  * removal of the dead ``config.value if hasattr(...)`` OptionInfo dance in
    ``run``,
  * removal of the fake ``--reload`` flag / ``run_with_reload``.
"""

import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

import meta_mcp.config.loader as loader_module
import meta_mcp.server.meta_server as meta_server_module
from meta_mcp import main as main_module
from meta_mcp.config.models import Tool

runner = CliRunner()


# ---------------------------------------------------------------------------
# main_uvx(): top-level option shim
# ---------------------------------------------------------------------------


def test_main_uvx_top_level_option_routes_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`meta-mcp --config x.yaml --web-ui` must route to the `start` command."""
    monkeypatch.setattr(sys, "argv", ["meta-mcp", "--config", "x.yaml", "--web-ui"])
    mock_start = Mock()
    monkeypatch.setattr(main_module, "_start_server", mock_start)

    # main_uvx() dispatches through the real typer app for this path, which
    # always calls sys.exit() on completion (standalone_mode) -- 0 on success.
    with pytest.raises(SystemExit) as exc_info:
        main_module.main_uvx()

    assert exc_info.value.code == 0
    assert sys.argv[1] == "start"
    mock_start.assert_called_once()
    kwargs = mock_start.call_args.kwargs
    assert kwargs["config"] == "x.yaml"
    assert kwargs["web_ui"] is True


def test_main_uvx_bare_no_args_behavior_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bare `meta-mcp` (no args) must still call `_start_server` directly."""
    monkeypatch.setattr(sys, "argv", ["meta-mcp"])
    mock_start = Mock()
    monkeypatch.setattr(main_module, "_start_server", mock_start)

    main_module.main_uvx()

    mock_start.assert_called_once_with(
        config=None,
        mcp_servers_json=None,
        web_ui=True,
        host=None,
        port=None,
        log_level="INFO",
        setup=True,
    )


@pytest.mark.parametrize(
    "flag", ["--help", "-h", "--install-completion", "--show-completion"]
)
def test_main_uvx_does_not_rewrite_recognized_top_level_flags(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    """Recognized top-level flags must reach `app()` unmodified (no `start` insert)."""
    monkeypatch.setattr(sys, "argv", ["meta-mcp", flag])
    mock_app = Mock()
    monkeypatch.setattr(main_module, "app", mock_app)

    main_module.main_uvx()

    assert sys.argv == ["meta-mcp", flag]
    mock_app.assert_called_once()


def test_main_uvx_help_still_shows_help(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`meta-mcp --help` must still show the top-level help, not `start --help`."""
    monkeypatch.setattr(sys, "argv", ["meta-mcp", "--help"])

    with pytest.raises(SystemExit) as exc_info:
        main_module.main_uvx()

    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "Usage" in captured.out
    # The full command list (including "start" itself) is still shown, proving
    # we reached the top-level help and were not routed into `start --help`.
    assert "start" in captured.out
    assert "serve" in captured.out


# ---------------------------------------------------------------------------
# regenerate-embeddings: attribute fixes
# ---------------------------------------------------------------------------


class _FakeVectorRouter:
    def __init__(self, update_result: bool = True) -> None:
        self.update_calls: list[list[Tool]] = []
        self.update_result = update_result

    async def update_tool_embeddings(self, tools: list[Tool]) -> bool:
        self.update_calls.append(list(tools))
        return self.update_result


class _FakeRoutingEngine:
    def __init__(self, routers: dict[str, Any]) -> None:
        self.routers = routers


class _FakeEmbeddingService:
    def __init__(self, embedding_dimension: int | None = 384) -> None:
        self.clear_cache_called = False
        self.embedding_dimension = embedding_dimension

    async def clear_cache(self) -> None:
        self.clear_cache_called = True

    def resolve_dimension(self) -> int:
        return self.embedding_dimension or 384


class _FakeVectorStore:
    def __init__(self) -> None:
        self.recreate_calls: list[int] = []

    async def recreate_tools_collection(self, dimension: int) -> None:
        self.recreate_calls.append(dimension)


class _FakeMetaMCPServer:
    """Stand-in for MetaMCPServer exposing only what regenerate-embeddings uses."""

    def __init__(
        self,
        tools: list[Tool],
        routers: dict[str, Any],
        embedding_service: Any = None,
        vector_store: Any = None,
    ) -> None:
        self._tools = tools
        self._routers = routers
        self._embedding_service = embedding_service
        self._vector_store = vector_store
        self.shutdown_called = False

    def __call__(
        self, config: Any, config_path: str | None = None
    ) -> "_FakeMetaMCPServer":
        # Mimics the constructor: MetaMCPServer(server_config, config_path)
        self.config = config
        self.config_path = config_path
        self.available_tools = self._tools
        self.routing_engine = _FakeRoutingEngine(self._routers)
        self.embedding_service = self._embedding_service
        self.vector_store = self._vector_store
        return self

    async def initialize(self, embed_tools: bool = True) -> None:
        self.initialize_embed_tools = embed_tools
        return None

    async def shutdown(self) -> None:
        self.shutdown_called = True


def _install_fake_server(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tools: list[Tool] | None = None,
    routers: dict[str, Any] | None = None,
    embedding_service: Any = None,
    vector_store: Any = None,
) -> _FakeMetaMCPServer:
    if tools is None:
        tools = [
            Tool(id="srv.tool1", name="tool1", server_name="srv", description="d1"),
        ]
    if routers is None:
        routers = {"vector": _FakeVectorRouter()}
    if vector_store is None:
        vector_store = _FakeVectorStore()

    fake = _FakeMetaMCPServer(tools, routers, embedding_service, vector_store)
    monkeypatch.setattr(loader_module, "load_config", lambda *a, **k: object())
    monkeypatch.setattr(meta_server_module, "MetaMCPServer", fake)
    return fake


def test_regenerate_embeddings_runs_end_to_end_without_attribute_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_server(monkeypatch)

    result = runner.invoke(main_module.app, ["regenerate-embeddings"])

    assert result.exit_code == 0, result.output
    assert "Regeneration failed" not in result.output
    assert fake.shutdown_called is True
    # The command owns the single embed pass, so it must ask initialize() to
    # skip its own eager embed+upsert.
    assert fake.initialize_embed_tools is False
    vector_router = fake.routing_engine.routers["vector"]
    assert len(vector_router.update_calls) == 1
    assert len(vector_router.update_calls[0]) == 1
    assert "Successfully regenerated embeddings for 1 tools" in result.output


def test_regenerate_embeddings_force_clears_embeddings_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = Tool(
        id="srv.tool1",
        name="tool1",
        server_name="srv",
        description="d1",
        embedding=[0.1, 0.2],
    )
    fake = _install_fake_server(monkeypatch, tools=[tool])

    result = runner.invoke(main_module.app, ["regenerate-embeddings", "--force"])

    assert result.exit_code == 0, result.output
    assert "Cleared existing embeddings" in result.output
    vector_router = fake.routing_engine.routers["vector"]
    (regenerated_tools,) = vector_router.update_calls
    assert regenerated_tools[0].embedding is None


def test_regenerate_embeddings_force_clears_embedding_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--force` must also clear the on-disk/in-memory embedding cache, not
    just the tools' in-memory `.embedding` attribute -- otherwise a poisoned
    or stale cache entry would just get re-served on the next `embed()` call.
    """
    embedding_service = _FakeEmbeddingService()
    fake = _install_fake_server(monkeypatch, embedding_service=embedding_service)

    result = runner.invoke(main_module.app, ["regenerate-embeddings", "--force"])

    assert result.exit_code == 0, result.output
    assert embedding_service.clear_cache_called is True
    assert fake.embedding_service is embedding_service


def test_regenerate_embeddings_force_without_embedding_service_does_not_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--force` with no embedding service configured must not raise."""
    fake = _install_fake_server(monkeypatch, embedding_service=None)

    result = runner.invoke(main_module.app, ["regenerate-embeddings", "--force"])

    assert result.exit_code == 0, result.output
    assert fake.embedding_service is None


def test_regenerate_embeddings_without_force_does_not_clear_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without `--force`, the embedding cache must be left untouched."""
    embedding_service = _FakeEmbeddingService()
    _install_fake_server(monkeypatch, embedding_service=embedding_service)

    result = runner.invoke(main_module.app, ["regenerate-embeddings"])

    assert result.exit_code == 0, result.output
    assert embedding_service.clear_cache_called is False


def test_regenerate_embeddings_reports_when_vector_router_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _install_fake_server(monkeypatch, routers={})

    result = runner.invoke(main_module.app, ["regenerate-embeddings"])

    assert result.exit_code == 0, result.output
    assert "doesn't support embedding updates" in result.output
    assert fake.shutdown_called is True


def test_regenerate_embeddings_force_recreates_collection_at_service_dimension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--force` must drop+recreate the tools collection at the ACTIVE
    embedding dimension before re-embedding, so stale pre-0.2.0 points / a
    dimension-mismatched collection are actually remediated.
    """
    vector_store = _FakeVectorStore()
    embedding_service = _FakeEmbeddingService(embedding_dimension=768)
    fake = _install_fake_server(
        monkeypatch,
        embedding_service=embedding_service,
        vector_store=vector_store,
    )

    result = runner.invoke(main_module.app, ["regenerate-embeddings", "--force"])

    assert result.exit_code == 0, result.output
    assert vector_store.recreate_calls == [768]
    assert "Recreated tools collection at 768 dimensions" in result.output
    assert fake.shutdown_called is True


def test_regenerate_embeddings_force_recreates_at_default_dimension_when_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no embedding service, `--force` recreates at the 384 default."""
    vector_store = _FakeVectorStore()
    _install_fake_server(monkeypatch, embedding_service=None, vector_store=vector_store)

    result = runner.invoke(main_module.app, ["regenerate-embeddings", "--force"])

    assert result.exit_code == 0, result.output
    assert vector_store.recreate_calls == [384]


def test_regenerate_embeddings_without_force_does_not_recreate_collection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-force behavior is unchanged: the collection is never recreated."""
    vector_store = _FakeVectorStore()
    _install_fake_server(monkeypatch, vector_store=vector_store)

    result = runner.invoke(main_module.app, ["regenerate-embeddings"])

    assert result.exit_code == 0, result.output
    assert vector_store.recreate_calls == []


def test_regenerate_embeddings_store_failure_exits_nonzero_without_checkmark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A storage failure (update_tool_embeddings -> False) must exit non-zero
    and NOT print the green success checkmark.
    """
    fake = _install_fake_server(
        monkeypatch, routers={"vector": _FakeVectorRouter(update_result=False)}
    )

    result = runner.invoke(main_module.app, ["regenerate-embeddings"])

    assert result.exit_code == 1, result.output
    assert "Successfully regenerated" not in result.output
    assert "Failed to store regenerated embeddings" in result.output
    assert fake.shutdown_called is True


# ---------------------------------------------------------------------------
# run: dead OptionInfo dance removed / plain values flow through unchanged
# ---------------------------------------------------------------------------


def test_run_command_passes_plain_config_string_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_file = tmp_path / "cfg.yaml"
    config_file.write_text("server:\n  name: test\nlogging:\n  file: null\n")

    captured: dict[str, Any] = {}

    class FakeServer:
        def __init__(self, config: Any, config_path: str | None) -> None:
            captured["ctor_config_path"] = config_path

        async def run(self) -> None:
            return None

    monkeypatch.setattr(main_module, "MetaMCPServer", FakeServer)

    result = runner.invoke(main_module.app, ["run", "--config", str(config_file)])

    assert result.exit_code == 0, result.output
    assert captured["ctor_config_path"] == str(config_file)
    assert isinstance(captured["ctor_config_path"], str)


# ---------------------------------------------------------------------------
# run: fake --reload flag / run_with_reload removed
# ---------------------------------------------------------------------------


def test_run_command_help_does_not_advertise_reload() -> None:
    result = runner.invoke(main_module.app, ["run", "--help"])

    assert result.exit_code == 0, result.output
    assert "--reload" not in result.output


def test_run_command_rejects_reload_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config_file = tmp_path / "cfg.yaml"
    config_file.write_text("server:\n  name: test\nlogging:\n  file: null\n")

    class FakeServer:
        def __init__(self, config: Any, config_path: str | None) -> None:
            pass

        async def run(self) -> None:
            return None

    monkeypatch.setattr(main_module, "MetaMCPServer", FakeServer)

    result = runner.invoke(
        main_module.app, ["run", "--config", str(config_file), "--reload"]
    )

    assert result.exit_code == 2
    assert "no such option" in result.output.lower()


def test_run_with_reload_function_removed() -> None:
    assert not hasattr(main_module, "run_with_reload")


# ---------------------------------------------------------------------------
# serve (_serve_stdio): web UI is force-disabled on the stdio path
# ---------------------------------------------------------------------------


def test_serve_stdio_disables_web_ui_even_when_config_enables_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`serve` must never leave the web UI enabled: Gradio's launch() prints to
    stdout and would corrupt the JSON-RPC channel. Even a config that enables
    the web UI must reach MetaMCPServer with `web_ui.enabled = False`.
    """
    config_yaml = tmp_path / "config.yaml"
    config_yaml.write_text(
        "server:\n  name: test\nweb_ui:\n  enabled: true\nlogging:\n  file: null\n"
    )

    captured: dict[str, Any] = {}

    class FakeMetaServer:
        def __init__(self, config: Any, config_path: str | None = None) -> None:
            captured["config"] = config

    class FakeMCPStdioServer:
        def __init__(self, meta_server: Any) -> None:
            pass

    monkeypatch.setattr(main_module, "MetaMCPServer", FakeMetaServer)
    monkeypatch.setattr(main_module, "MCPStdioServer", FakeMCPStdioServer)

    def fake_run(coro: Any) -> None:
        # Don't actually run the server; just close the coroutine cleanly so no
        # "coroutine was never awaited" warning is emitted.
        coro.close()

    monkeypatch.setattr(main_module.asyncio, "run", fake_run)

    main_module._serve_stdio(config=str(config_yaml), setup=False)

    assert captured["config"].web_ui.enabled is False
