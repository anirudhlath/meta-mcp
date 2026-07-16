"""Main entry point for MCP Deck."""

import asyncio
import contextlib
import logging
import os
import sys
from pathlib import Path

import typer
from rich.console import Console

from .config.loader import load_config
from .config.models import MetaMCPConfig
from .embeddings.service import DEFAULT_EMBEDDING_DIMENSION
from .health.checker import HealthChecker
from .server.mcp_stdio import MCPStdioServer
from .server.meta_server import MetaMCPServer
from .utils.logging import setup_logging

console = Console()
app = typer.Typer(
    name="mcpdeck",
    help=(
        "MCP Deck -- your command deck for MCP servers. Intelligent MCP "
        "router with automatic tool selection. Run 'mcpdeck' for automatic "
        "setup."
    ),
    no_args_is_help=False,  # Changed to allow no-args execution
)


def _load_config_or_exit(
    config: str | None,
    mcp_servers_json: str | None,
    error_console: Console,
) -> MetaMCPConfig:
    """Load configuration, or print the error and exit non-zero on failure.

    Args:
        config: Path to the main configuration file (or ``None``).
        mcp_servers_json: Path to an mcp-servers.json file (or ``None``).
        error_console: Console the error is printed to -- the module-level
            (stdout) console for the dashboard paths, or the stderr console on
            the ``serve`` stdio path where stdout is reserved for JSON-RPC.
    """
    try:
        return load_config(config, mcp_servers_json)
    except Exception as e:
        error_console.print(f"[red]Error loading configuration: {e}[/red]")
        sys.exit(1)


def _apply_cli_overrides(
    server_config: MetaMCPConfig,
    *,
    host: str | None,
    port: int | None,
    log_level: str | None,
    web_ui: bool,
) -> None:
    """Overlay CLI options onto a loaded config; only provided values win."""
    if host:
        server_config.server.host = host
    if port:
        server_config.server.port = port
    if log_level:
        server_config.logging.level = log_level.upper()
    if web_ui:
        server_config.web_ui.enabled = True


@app.command("run")
def run_server(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file",
    ),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to JSON file with MCP servers config (Claude Desktop format)",
    ),
    web_ui: bool = typer.Option(
        False,
        "--web-ui",
        help="Enable web UI interface",
    ),
    host: str | None = typer.Option(
        None,
        "--host",
        help="Server host (overrides config)",
    ),
    port: int | None = typer.Option(
        None,
        "--port",
        help="Server port (overrides config)",
    ),
    log_level: str | None = typer.Option(
        None,
        "--log-level",
        help="Log level (DEBUG, INFO, WARNING, ERROR)",
    ),
) -> None:
    """Start the MCP Deck server."""

    # Load configuration
    server_config = _load_config_or_exit(config, mcp_servers_json, console)

    # Override config with CLI arguments
    _apply_cli_overrides(
        server_config,
        host=host,
        port=port,
        log_level=log_level,
        web_ui=web_ui,
    )

    # Setup logging
    setup_logging(server_config.logging)
    logger = logging.getLogger(__name__)

    logger.info("Starting MCP Deck server")
    logger.info(f"Configuration: {config or 'default'}")
    logger.info(f"Web UI: {'enabled' if server_config.web_ui.enabled else 'disabled'}")

    # Create and run server
    server = MetaMCPServer(server_config, config)

    try:
        asyncio.run(server.run())
    except KeyboardInterrupt:
        logger.info("Received interrupt signal, shutting down...")
    except Exception as e:
        logger.error(f"Server error: {e}", exc_info=True)
        sys.exit(1)


@app.command()
def validate_config(
    config: str = typer.Argument(help="Path to configuration file to validate"),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to JSON file with MCP servers config (Claude Desktop format)",
    ),
) -> None:
    """Validate a configuration file."""
    try:
        server_config = load_config(config, mcp_servers_json)
        console.print("[green]✓ Configuration is valid[/green]")

        # Print summary
        console.print(f"Server: {server_config.server.name}")
        console.print(f"Strategy: {server_config.strategy.primary}")
        console.print(f"Child servers: {len(server_config.child_servers)}")
        console.print(
            f"Web UI: {'enabled' if server_config.web_ui.enabled else 'disabled'}"
        )

    except Exception as e:
        console.print(f"[red]✗ Configuration error: {e}[/red]")
        sys.exit(1)


@app.command()
def list_strategies() -> None:
    """List available tool selection strategies."""
    strategies = [
        ("vector", "Fast semantic similarity using embeddings"),
        ("llm", "AI-powered tool selection using local LLMs"),
        ("rag", "Context-augmented selection using retrieved documentation"),
    ]

    console.print("[bold]Available tool selection strategies:[/bold]\n")
    for name, description in strategies:
        console.print(f"  [blue]{name}[/blue]: {description}")


@app.command()
def debug_vector(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file",
    ),
    query: str = typer.Option(
        "list files",
        "--query",
        "-q",
        help="Test query for vector search",
    ),
) -> None:
    """Debug vector search functionality."""

    async def run_debug():
        try:
            from .config.loader import load_config
            from .vector_store.qdrant_client import QdrantVectorStore

            server_config = load_config(config)
            console.print(f"[blue]Testing vector search with query: '{query}'[/blue]")
            console.print(
                f"[blue]Threshold: {server_config.strategy.vector_threshold}[/blue]\n"
            )

            # Initialize the vector store read-only: debug-vector only inspects
            # an existing index and never needs to create collections. Passing
            # create_if_missing=False avoids emitting spurious dimension
            # warnings and (worse) creating empty 384-dim collections against a
            # live non-384 setup.
            vector_store = QdrantVectorStore(server_config)
            await vector_store.initialize(create_if_missing=False)

            # Get collection info
            collection_info = await vector_store.get_collection_info()
            console.print("[bold]Collection Info:[/bold]")
            for collection, info in collection_info.items():
                console.print(f"  {collection}: {info.get('points_count', 0)} points")

            console.print()

        except Exception as e:
            console.print(f"[red]Debug failed: {e}[/red]")

    asyncio.run(run_debug())


@app.command()
def regenerate_embeddings(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file",
    ),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to JSON file with MCP servers config",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Force regeneration even if embeddings exist",
    ),
) -> None:
    """Regenerate tool embeddings to fix model mismatches."""

    async def run_regeneration():
        try:
            from .config.loader import load_config
            from .server.meta_server import MetaMCPServer

            console.print("[blue]Regenerating tool embeddings...[/blue]")

            # Load config and create server
            server_config = load_config(config, mcp_servers_json)
            server = MetaMCPServer(server_config, config)

            # Initialize server components (populates available_tools via tool
            # discovery). embed_tools=False skips initialize()'s own eager
            # embed+upsert of every tool: this command owns the single embed
            # pass below, so letting initialize() do it too would embed (and,
            # under --force which then recreates the collection, discard)
            # every tool twice.
            await server.initialize(embed_tools=False)

            # Get all available tools discovered from child servers
            tools = list(server.available_tools)

            console.print(f"Found {len(tools)} tools to re-embed")

            if force:
                # Clear existing embeddings so they are recomputed below
                for tool in tools:
                    tool.embedding = None
                console.print("Cleared existing embeddings")

                if server.embedding_service is not None:
                    await server.embedding_service.clear_cache()
                    console.print("Cleared embedding cache")

                # Drop and recreate the tools collection at the ACTIVE
                # embedding dimension. Without this, stale pre-0.2.0 integer-id
                # points survive and a dimension-mismatched collection rejects
                # every upsert -- the exact conditions --force is meant to
                # remediate.
                if server.vector_store is not None:
                    if (
                        server.embedding_service is not None
                        and server.embedding_service.embedding_dimension is not None
                    ):
                        dimension = server.embedding_service.resolve_dimension()
                    else:
                        dimension = DEFAULT_EMBEDDING_DIMENSION
                    await server.vector_store.recreate_tools_collection(dimension)
                    console.print(
                        f"Recreated tools collection at {dimension} dimensions"
                    )

            # Regenerate embeddings using the vector router's embedding service
            vector_router = (
                server.routing_engine.routers.get("vector")
                if server.routing_engine
                else None
            )

            if vector_router is None:
                await server.shutdown()
                console.print(
                    "[red]✗ Current router doesn't support embedding updates[/red]"
                )
                return

            store_ok = await vector_router.update_tool_embeddings(tools)
            await server.shutdown()

            if store_ok:
                console.print(
                    f"[green]✓ Successfully regenerated embeddings for {len(tools)} tools[/green]"
                )
            else:
                # update_tool_embeddings caught a real storage failure (e.g. a
                # rejected upsert). Report it honestly instead of printing a
                # false green checkmark, and exit non-zero.
                console.print(
                    "[red]✗ Failed to store regenerated embeddings in the "
                    "vector store (see logs above)[/red]"
                )
                sys.exit(1)

        except Exception as e:
            console.print(f"[red]Regeneration failed: {e}[/red]")
            import traceback

            if force:  # Show full traceback in debug mode
                traceback.print_exc()
            sys.exit(1)

    asyncio.run(run_regeneration())


@app.command()
def init_config(
    output: str = typer.Option(
        "mcpdeck.yaml",
        "--output",
        "-o",
        help="Output configuration file path",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing file",
    ),
) -> None:
    """Initialize a new configuration file with defaults."""
    output_path = Path(output)

    if output_path.exists() and not force:
        console.print(
            f"[red]File {output} already exists. Use --force to overwrite.[/red]"
        )
        sys.exit(1)

    # Create default config
    default_config = MetaMCPConfig()

    # Save to file
    from .config.loader import save_config

    save_config(default_config, str(output_path))

    console.print(f"[green]✓ Configuration file created: {output}[/green]")
    console.print("Edit the file to add your child servers and customize settings.")


@app.command()
def health(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file",
    ),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to JSON file with MCP servers config (Claude Desktop format)",
    ),
    fix: bool = typer.Option(
        False,
        "--fix",
        help="Automatically fix issues where possible",
    ),
    setup_docker: bool = typer.Option(
        False,
        "--setup-docker",
        help="Start required Docker services",
    ),
    download_models: bool = typer.Option(
        False,
        "--download-models",
        help="Download missing models",
    ),
    output_format: str = typer.Option(
        "text",
        "--output-format",
        help="Output format (text|json)",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show detailed output",
    ),
) -> None:
    """Check system health and dependencies."""

    async def run_health_check():
        checker = HealthChecker(console)
        result = await checker.run_health_check(
            config_path=config,
            mcp_servers_json=mcp_servers_json,
            fix_issues=fix,
            setup_docker=setup_docker,
            download_models=download_models,
            verbose=verbose,
            output_format=output_format,
        )

        # Handle output format
        if output_format == "json":
            import json

            # Print JSON to stdout for proper parsing
            print(json.dumps(result, indent=2))
            if result.get("summary", {}).get("issues_found", 0) > 0:
                sys.exit(1)
        else:
            # Text output already displayed by the checker
            summary = result.get("summary", {})
            if summary.get("issues_found", 0) > 0:
                sys.exit(1)

    try:
        asyncio.run(run_health_check())
    except KeyboardInterrupt:
        console.print("\n[yellow]Health check interrupted[/yellow]")
        sys.exit(1)
    except Exception as e:
        console.print(f"[red]Health check failed: {e}[/red]")
        if verbose:
            raise
        sys.exit(1)


def find_config_files() -> tuple[str | None, str | None]:
    """Find configuration files in standard locations."""
    # Look for main config. New mcpdeck-branded paths are searched first;
    # the meta-mcp-era paths remain as a back-compat fallback for existing
    # installs so they keep working unmodified after the rename.
    config_paths = [
        "config/mcpdeck.yaml",
        "mcpdeck.yaml",
        os.path.expanduser("~/.mcpdeck/config.yaml"),
        "config/meta-server.yaml",
        "meta-server.yaml",
        os.path.expanduser("~/.meta-mcp/config.yaml"),
        "/etc/meta-mcp/config.yaml",
    ]

    config_file = None
    for path in config_paths:
        if Path(path).exists():
            config_file = path
            break

    # Look for MCP servers JSON
    mcp_json_paths = [
        "mcp-servers.json",
        os.path.expanduser(
            "~/Library/Application Support/Claude/claude_desktop_config.json"
        ),  # macOS
        os.path.expanduser(
            "~/.config/claude/claude_desktop_config.json"
        ),  # Linux/Windows
        os.path.expanduser("~/.claude/claude_desktop_config.json"),  # Alternative
    ]

    mcp_json_file = None
    for path in mcp_json_paths:
        if Path(path).exists():
            mcp_json_file = path
            break

    return config_file, mcp_json_file


async def auto_setup() -> bool:
    """Automatically set up required infrastructure."""
    try:
        from .health.setup_manager import SetupManager

        console.print("[blue]Setting up MCP Deck infrastructure...[/blue]")

        setup_manager = SetupManager(console)

        # Check and setup container runtime
        runtime_ok = await setup_manager.setup_container_runtime()
        if not runtime_ok:
            console.print("[red]Failed to setup container runtime[/red]")
            return False

        # Setup Qdrant
        qdrant_ok = await setup_manager.setup_qdrant()
        if not qdrant_ok:
            console.print("[red]Failed to setup Qdrant[/red]")
            return False

        console.print("[green]✓ Infrastructure setup complete[/green]")
        return True

    except Exception as e:
        console.print(f"[red]Setup failed: {e}[/red]")
        return False


def _start_server(
    config: str | None = None,
    mcp_servers_json: str | None = None,
    web_ui: bool = True,
    host: str | None = None,
    port: int | None = None,
    log_level: str = "INFO",
    setup: bool = True,
) -> None:
    """Internal function to start MCP Deck with automatic setup."""

    # Auto-detect config files if not provided
    if config is None or mcp_servers_json is None:
        auto_config, auto_mcp_json = find_config_files()
        if config is None:
            config = auto_config
        if mcp_servers_json is None:
            mcp_servers_json = auto_mcp_json

    console.print("[blue]Starting MCP Deck...[/blue]")

    if config:
        console.print(f"Using config: {config}")
    else:
        console.print("Using default configuration")

    if mcp_servers_json:
        console.print(f"Using MCP servers: {mcp_servers_json}")
    else:
        console.print("[yellow]No MCP servers configuration found[/yellow]")

    # Auto-setup infrastructure if requested
    if setup:
        setup_success = asyncio.run(auto_setup())
        if not setup_success:
            console.print("[yellow]Continuing without full setup...[/yellow]")

    # Load configuration
    server_config = _load_config_or_exit(config, mcp_servers_json, console)

    # Override config with CLI arguments
    _apply_cli_overrides(
        server_config,
        host=host,
        port=port,
        log_level=log_level,
        web_ui=web_ui,
    )

    # Setup logging
    setup_logging(server_config.logging)
    logger = logging.getLogger(__name__)

    logger.info("Starting MCP Deck server")
    logger.info(f"Configuration: {config or 'default'}")
    logger.info(f"Web UI: {'enabled' if server_config.web_ui.enabled else 'disabled'}")

    # Create and run server
    server = MetaMCPServer(server_config, config)

    try:
        asyncio.run(server.run())
    except KeyboardInterrupt:
        logger.info("Received interrupt signal, shutting down...")
    except Exception as e:
        logger.error(f"Server error: {e}", exc_info=True)
        sys.exit(1)


@app.command()
def start(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file (auto-detected if not provided)",
    ),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to MCP servers JSON file (auto-detected if not provided)",
    ),
    web_ui: bool = typer.Option(
        True,
        "--web-ui/--no-web-ui",
        help="Enable web UI interface",
    ),
    host: str | None = typer.Option(
        None,
        "--host",
        help="Server host",
    ),
    port: int | None = typer.Option(
        None,
        "--port",
        help="Server port",
    ),
    log_level: str = typer.Option(
        "INFO",
        "--log-level",
        help="Log level (DEBUG, INFO, WARNING, ERROR)",
    ),
    setup: bool = typer.Option(
        True,
        "--setup/--no-setup",
        help="Automatically setup infrastructure",
    ),
) -> None:
    """Start MCP Deck with automatic setup (uvx-friendly command)."""
    _start_server(
        config=config,
        mcp_servers_json=mcp_servers_json,
        web_ui=web_ui,
        host=host,
        port=port,
        log_level=log_level,
        setup=setup,
    )


def _serve_stdio(
    config: str | None = None,
    mcp_servers_json: str | None = None,
    log_level: str = "INFO",
    setup: bool = False,
) -> None:
    """Run the north-bound MCP server over stdio.

    stdout is reserved for JSON-RPC: all human/log output goes to stderr.
    """
    err_console = Console(stderr=True)

    # Optional infrastructure setup. auto_setup() prints via the module-level
    # (stdout) console, so redirect its output to stderr to keep stdout clean.
    if setup:
        with contextlib.redirect_stdout(sys.stderr):
            setup_success = asyncio.run(auto_setup())
        if not setup_success:
            err_console.print("[yellow]Continuing without full setup...[/yellow]")

    # Load configuration
    server_config = _load_config_or_exit(config, mcp_servers_json, err_console)

    server_config.logging.level = log_level.upper()

    # Console logs must go to stderr; file logging is unchanged.
    setup_logging(server_config.logging, console_stderr=True)
    logger = logging.getLogger(__name__)
    logger.info("Starting MCP Deck stdio server")

    # The web UI is never available on the serve (stdio) path. Gradio's
    # launch() prints "Running on local URL: ..." to *stdout*, which would
    # corrupt the JSON-RPC channel, and it would bind an unrequested dashboard
    # port. Force it off regardless of what the loaded config requested.
    if server_config.web_ui.enabled:
        logger.info(
            "Web UI is not available in serve mode; disabling it "
            "(use `mcpdeck start` for the dashboard)"
        )
        server_config.web_ui.enabled = False

    meta_server = MetaMCPServer(server_config, config)
    mcp_server = MCPStdioServer(meta_server)

    async def _run() -> None:
        # initialize() runs inside the try so the finally's shutdown()
        # (idempotent and partial-init-safe) always runs -- a
        # KeyboardInterrupt/CancelledError mid-init would otherwise orphan
        # spawned child processes.
        try:
            await meta_server.initialize()
            await mcp_server.run()
        finally:
            await meta_server.shutdown()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        logger.info("Received interrupt signal, shutting down...")
    except Exception as e:
        logger.error(f"Server error: {e}", exc_info=True)
        sys.exit(1)


@app.command()
def serve(
    config: str | None = typer.Option(
        None,
        "--config",
        "-c",
        help="Path to configuration file",
    ),
    mcp_servers_json: str | None = typer.Option(
        None,
        "--mcp-servers-json",
        help="Path to JSON file with MCP servers config (Claude Desktop format)",
    ),
    log_level: str = typer.Option(
        "INFO",
        "--log-level",
        help="Log level (DEBUG, INFO, WARNING, ERROR)",
    ),
    setup: bool = typer.Option(
        False,
        "--setup/--no-setup",
        help="Automatically setup infrastructure (Qdrant) before serving",
    ),
) -> None:
    """Run the MCP server over stdio (for Claude Desktop / Claude Code).

    stdout carries only JSON-RPC; logs and other output go to stderr.
    """
    _serve_stdio(
        config=config,
        mcp_servers_json=mcp_servers_json,
        log_level=log_level,
        setup=setup,
    )


_TOP_LEVEL_FLAGS = {"--help", "-h", "--install-completion", "--show-completion"}


def main_uvx() -> None:
    """Main entry point for uvx execution."""
    # If no arguments provided, use the start command with defaults
    if len(sys.argv) == 1:
        # Call internal function directly to avoid Typer OptionInfo issues
        _start_server(
            config=None,
            mcp_servers_json=None,
            web_ui=True,
            host=None,
            port=None,
            log_level="INFO",
            setup=True,
        )
    else:
        # Documented invocations like `mcpdeck --config x.yaml --web-ui` pass
        # options with no explicit subcommand; Typer would otherwise reject
        # them as unknown top-level options. Insert the implicit `start`
        # subcommand, unless the first argument is a recognized top-level
        # flag that must reach `app()` unmodified.
        if sys.argv[1].startswith("-") and sys.argv[1] not in _TOP_LEVEL_FLAGS:
            sys.argv.insert(1, "start")
        # Use normal typer app
        app()


if __name__ == "__main__":
    app()
