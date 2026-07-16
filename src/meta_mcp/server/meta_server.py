"""Meta MCP Server implementation with full integration."""

import asyncio
import signal
import time
from typing import Any

from ..child_servers.manager import ChildServerManager
from ..config.models import MetaMCPConfig, Tool
from ..embeddings.service import DEFAULT_EMBEDDING_DIMENSION, EmbeddingService
from ..llm.lm_studio_client import LMStudioClient
from ..rag.pipeline import RAGPipeline
from ..routing.base import SelectionContext
from ..routing.llm_router import LLMRouter
from ..routing.rag_router import RAGRouter
from ..routing.vector_router import VectorSearchRouter
from ..utils.logging import get_logger
from ..vector_store.qdrant_client import QdrantVectorStore
from ..web_ui.gradio_app import GradioWebInterface

logger = get_logger(__name__)


class RoutingEngine:
    """Manages multiple routing strategies."""

    def __init__(self, config: MetaMCPConfig):
        self.config = config
        self.logger = get_logger(__name__)
        self.routers: dict[str, Any] = {}
        self.primary_strategy = config.strategy.primary
        self.fallback_strategy = config.strategy.fallback

    async def initialize(
        self,
        embedding_service: EmbeddingService | None,
        vector_store: QdrantVectorStore | None,
        llm_client: LMStudioClient | None,
        rag_pipeline: RAGPipeline | None,
    ) -> None:
        """Initialize the routing strategies whose dependencies are available.

        Any component may be ``None`` when its backend failed to start; routers
        that need it are simply skipped so the server still comes up. A router
        that fails to initialize is dropped rather than aborting the engine.
        """
        self.logger.info("Initializing routing engine")

        # Vector search router (needs embeddings + vector store)
        if embedding_service is not None and vector_store is not None:
            try:
                self.routers["vector"] = VectorSearchRouter(
                    self.config, embedding_service, vector_store
                )
                await self.routers["vector"].initialize()
            except Exception as e:
                self.routers.pop("vector", None)
                self.logger.warning("Vector router unavailable", error=str(e))

        # LLM router (needs the LLM client)
        if llm_client is not None:
            try:
                self.routers["llm"] = LLMRouter(self.config, llm_client)
                await self.routers["llm"].initialize()
            except Exception as e:
                self.routers.pop("llm", None)
                self.logger.warning("LLM router unavailable", error=str(e))

        # RAG router (needs the RAG pipeline + LLM client)
        if rag_pipeline is not None and llm_client is not None:
            try:
                self.routers["rag"] = RAGRouter(self.config, rag_pipeline, llm_client)
                await self.routers["rag"].initialize()
            except Exception as e:
                self.routers.pop("rag", None)
                self.logger.warning("RAG router unavailable", error=str(e))

        self.logger.info(
            f"Routing engine initialized with {len(self.routers)} strategies"
        )

    async def select_tools(
        self, context: SelectionContext, available_tools: list[Tool]
    ) -> Any:
        """Select tools using the configured strategy with fallback."""
        # Try primary strategy
        try:
            router = self.routers[self.primary_strategy]
            result = await router.select_tools_with_metrics(context, available_tools)
            if result.tools or result.confidence_score > 0.3:
                return result
        except Exception as e:
            self.logger.warning(
                "Primary strategy failed",
                strategy=self.primary_strategy,
                error=str(e),
            )

        # Try fallback strategy if different
        if self.fallback_strategy != self.primary_strategy:
            try:
                router = self.routers[self.fallback_strategy]
                result = await router.select_tools_with_metrics(
                    context, available_tools
                )
                result.metadata["used_fallback"] = True
                return result
            except Exception as e:
                self.logger.error(
                    "Fallback strategy failed",
                    strategy=self.fallback_strategy,
                    error=str(e),
                )

        # Final fallback - return all tools limited by max_tools
        from ..routing.base import FallbackRouter

        fallback_router = FallbackRouter(self.config)
        await fallback_router.initialize()
        return await fallback_router.select_tools_with_metrics(context, available_tools)

    async def cleanup(self) -> None:
        """Clean up all routers."""
        for router in self.routers.values():
            await router.cleanup()


class MetaMCPServer:
    """Meta MCP Server that intelligently routes requests to child servers."""

    def __init__(self, config: MetaMCPConfig, config_path: str | None = None):
        self.config = config
        self.config_path = config_path
        self.logger = get_logger(__name__)
        self._running = False
        self._shutdown_complete = False
        self._shutdown_event = asyncio.Event()
        self._start_time = time.time()
        self._total_requests = 0
        self._total_response_time = 0.0

        # Core components
        self.child_manager: ChildServerManager | None = None
        self.embedding_service: EmbeddingService | None = None
        self.vector_store: QdrantVectorStore | None = None
        self.llm_client: LMStudioClient | None = None
        self.rag_pipeline: RAGPipeline | None = None
        self.routing_engine: RoutingEngine | None = None
        self.web_interface: GradioWebInterface | None = None

        # State
        self.available_tools: list[Tool] = []

    async def initialize(self, embed_tools: bool = True) -> None:
        """Initialize all server components resiliently.

        Failures of the embedding service, vector store, LLM client or RAG
        pipeline are downgraded to warnings and leave that component ``None`` so
        the server still comes up and exposes its child tools. Only the child
        manager and tool discovery are essential to the north-bound surface;
        everything else degrades gracefully.

        Args:
            embed_tools: When ``False``, tool discovery still runs but the
                one-shot embed+upsert of every tool is skipped. Used by
                ``regenerate-embeddings``, which owns the (single) embed pass
                itself and would otherwise pay for embedding every tool twice.
        """
        self.logger.info("Initializing Meta MCP Server")

        # Embedding service
        try:
            self.embedding_service = EmbeddingService(self.config)
            await self.embedding_service.initialize()
        except Exception as e:
            self.embedding_service = None
            self.logger.warning(
                "Embedding service unavailable; continuing without it", error=str(e)
            )

        # Vector store -- collection vector size must match whatever the
        # embedding service actually produces, not a hardcoded default.
        try:
            self.vector_store = QdrantVectorStore(self.config)
            if (
                self.embedding_service is not None
                and self.embedding_service.embedding_dimension is not None
            ):
                embedding_dimension = self.embedding_service.resolve_dimension()
            else:
                embedding_dimension = DEFAULT_EMBEDDING_DIMENSION
                self.logger.warning(
                    "Embedding service unavailable or dimension unknown; "
                    f"defaulting vector store to {DEFAULT_EMBEDDING_DIMENSION} "
                    "dimensions",
                )
            await self.vector_store.initialize(embedding_dimension)
        except Exception as e:
            self.vector_store = None
            self.logger.warning(
                "Vector store unavailable; continuing without it", error=str(e)
            )

        # LLM client
        try:
            self.llm_client = LMStudioClient(self.config)
            await self.llm_client.initialize()
        except Exception as e:
            self.llm_client = None
            self.logger.warning(
                "LLM client unavailable; continuing without it", error=str(e)
            )

        # RAG pipeline (needs embeddings, vector store and the LLM client)
        if (
            self.embedding_service is not None
            and self.vector_store is not None
            and self.llm_client is not None
        ):
            try:
                self.rag_pipeline = RAGPipeline(
                    self.config,
                    self.embedding_service,
                    self.vector_store,
                    self.llm_client,
                )
                await self.rag_pipeline.initialize()
            except Exception as e:
                self.rag_pipeline = None
                self.logger.warning(
                    "RAG pipeline unavailable; continuing without it", error=str(e)
                )

        # Routing engine (skips routers whose dependencies are missing)
        try:
            self.routing_engine = RoutingEngine(self.config)
            await self.routing_engine.initialize(
                self.embedding_service,
                self.vector_store,
                self.llm_client,
                self.rag_pipeline,
            )
        except Exception as e:
            self.routing_engine = None
            self.logger.warning(
                "Routing engine unavailable; falling back to unranked tools",
                error=str(e),
            )

        # Child server manager (essential -- per-child failures are isolated
        # inside the manager, so one bad child never kills the others)
        try:
            self.child_manager = ChildServerManager(self.config)
            await self.child_manager.initialize()
        except Exception as e:
            self.child_manager = None
            self.logger.warning("Child server manager failed", error=str(e))

        # Update available tools and their embeddings
        await self._update_available_tools(embed_tools=embed_tools)

        # Web interface (never fatal)
        if self.config.web_ui.enabled:
            try:
                self.web_interface = GradioWebInterface(self.config, self)
                if self.config_path:
                    self.web_interface.set_config_path(self.config_path)
                await self.web_interface.start()
            except Exception as e:
                self.web_interface = None
                self.logger.warning("Web UI failed to start; continuing", error=str(e))

        self._running = True
        self.logger.info("Meta MCP Server initialized successfully")

    async def _update_available_tools(self, embed_tools: bool = True) -> None:
        """Update available tools from child servers and generate embeddings.

        Args:
            embed_tools: When ``False``, tools are still discovered from the
                child servers but the vector router's ``update_tool_embeddings``
                call is skipped, so no embeddings are computed or upserted here.
        """
        if not self.child_manager:
            return

        try:
            # Get all tools from child servers
            self.available_tools = await self.child_manager.get_all_tools()

            # Update embeddings for vector search
            if (
                embed_tools
                and self.routing_engine
                and "vector" in self.routing_engine.routers
            ):
                vector_router = self.routing_engine.routers["vector"]
                await vector_router.update_tool_embeddings(self.available_tools)

            self.logger.info(f"Updated {len(self.available_tools)} available tools")

        except Exception as e:
            self.logger.error("Failed to update available tools", error=str(e))

    async def run(self) -> None:
        """Run the Meta MCP Server."""
        try:
            # Setup signal handlers for graceful shutdown
            for sig in [signal.SIGINT, signal.SIGTERM]:
                signal.signal(sig, self._signal_handler)

            # Initialize server
            await self.initialize()

            self._running = True
            self.logger.info(
                "Meta MCP Server started",
                host=self.config.server.host,
                port=self.config.server.port,
                strategy=self.config.strategy.primary,
                child_servers=len(self.config.child_servers),
                tools_available=len(self.available_tools),
            )

            # Start web interface if enabled
            if self.web_interface:
                web_task = asyncio.create_task(self._run_web_interface())
            else:
                web_task = None

            # Start health check task
            health_task = asyncio.create_task(self._health_check_loop())

            try:
                # Wait for shutdown signal
                await self._shutdown_event.wait()
            finally:
                # Cancel background tasks
                if web_task and not web_task.done():
                    web_task.cancel()
                if health_task and not health_task.done():
                    health_task.cancel()

        except Exception as e:
            self.logger.error(f"Server error: {e}", exc_info=True)
            raise
        finally:
            await self.shutdown()

    async def _run_web_interface(self) -> None:
        """Run the web interface using Gradio."""
        if not self.web_interface:
            return

        # Gradio interface runs in its own thread, so just wait for shutdown
        try:
            await self._shutdown_event.wait()
        except asyncio.CancelledError:
            pass

    async def _health_check_loop(self) -> None:
        """Periodic health check for child servers."""
        while self._running:
            try:
                if self.child_manager:
                    await self.child_manager.health_check()
                await asyncio.sleep(30)  # Check every 30 seconds
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.logger.warning("Health check failed", error=str(e))
                await asyncio.sleep(30)

    def _signal_handler(self, signum: int, frame) -> None:
        """Handle shutdown signals."""
        self.logger.info(f"Received signal {signum}, initiating shutdown")
        self._shutdown_event.set()

    async def shutdown(self) -> None:
        """Shutdown the server gracefully.

        Cleans up whatever components exist regardless of ``_running`` so a
        server that crashed partway through ``initialize()`` (leaving child
        processes spawned) is still torn down. Guarded so it is safe to call
        more than once -- subsequent calls are no-ops.
        """
        if self._shutdown_complete:
            return
        self._shutdown_complete = True

        self.logger.info("Shutting down Meta MCP Server")
        self._running = False

        try:
            # Shutdown components in reverse order
            if self.web_interface:
                await self.web_interface.shutdown()

            if self.child_manager:
                await self.child_manager.shutdown()

            if self.routing_engine:
                await self.routing_engine.cleanup()

            if self.rag_pipeline:
                await self.rag_pipeline.cleanup()

            if self.llm_client:
                await self.llm_client.cleanup()

            if self.embedding_service:
                await self.embedding_service.cleanup()

            # Vector store doesn't need explicit cleanup for Qdrant client

        except Exception as e:
            self.logger.error("Error during shutdown", error=str(e))

        self.logger.info("Meta MCP Server shutdown complete")

    async def list_tools(self) -> list[Tool]:
        """List all available tools from child servers.

        Returns:
            List of available tools.
        """
        return self.available_tools

    async def select_tools_for_context(
        self, query: str, context: dict[str, Any] | None = None
    ) -> list[Tool]:
        """Select tools based on query and context.

        Args:
            query: User query or context.
            context: Additional context information.

        Returns:
            List of selected tools.
        """
        if not self.routing_engine:
            return self.available_tools[: self.config.strategy.max_tools]

        # Build selection context
        selection_context = SelectionContext(
            query=query,
            recent_messages=context.get("recent_messages", []) if context else [],
            active_tools=context.get("active_tools", []) if context else [],
            user_preferences=context.get("user_preferences", {}) if context else {},
        )

        # Select tools using routing engine
        result = await self.routing_engine.select_tools(
            selection_context, self.available_tools
        )

        # Log selection result
        self.logger.info(
            "Tool selection completed",
            strategy=result.strategy_used,
            tools_selected=len(result.tools),
            confidence=result.confidence_score,
            query_length=len(query),
        )

        return result.tools

    async def call_tool(self, tool_name: str, arguments: dict) -> dict:
        """Call a tool on the appropriate child server.

        Args:
            tool_name: Name of the tool to call (format: server.tool).
            arguments: Tool arguments.

        Returns:
            Tool execution result.
        """
        start_time = time.time()
        self._total_requests += 1

        try:
            self.logger.info(f"Tool call requested: {tool_name}")

            if not self.child_manager:
                raise RuntimeError("Child server manager not initialized")

            # Forward to child manager
            result = await self.child_manager.call_tool(tool_name, arguments)

            # Update metrics
            response_time = (time.time() - start_time) * 1000
            self._total_response_time += response_time
            self._avg_response_time = self._total_response_time / self._total_requests

            # Update tool usage statistics
            if self.routing_engine and "vector" in self.routing_engine.routers:
                vector_router = self.routing_engine.routers["vector"]
                # Find tool and update usage
                for tool in self.available_tools:
                    if tool.id == tool_name:
                        tool.usage_count += 1
                        tool.last_used = time.strftime("%Y-%m-%dT%H:%M:%SZ")
                        await vector_router.update_tool_usage(
                            tool.id, tool.usage_count, tool.last_used
                        )
                        break

            return result

        except Exception as e:
            self.logger.error("Tool call failed", tool=tool_name, error=str(e))
            raise

    def get_status(self) -> dict:
        """Get server status information.

        Returns:
            Server status dictionary.
        """
        return {
            "running": self._running,
            "config": {
                "strategy": self.config.strategy.primary,
                "fallback_strategy": self.config.strategy.fallback,
                "child_servers": len(self.config.child_servers),
                "web_ui_enabled": self.config.web_ui.enabled,
            },
            "tools": {
                "total_available": len(self.available_tools),
            },
            "components": {
                "child_manager": self.child_manager is not None,
                "embedding_service": self.embedding_service is not None,
                "vector_store": self.vector_store is not None,
                "llm_client": self.llm_client is not None,
                "rag_pipeline": self.rag_pipeline is not None,
                "routing_engine": self.routing_engine is not None,
                "web_interface": self.web_interface is not None,
            },
            "performance": {
                "total_requests": self._total_requests,
                "avg_response_time_ms": round(
                    getattr(self, "_avg_response_time", 0.0), 2
                ),
                "uptime_seconds": int(time.time() - self._start_time),
            },
        }

    async def get_metrics(self) -> dict:
        """Get detailed performance metrics.

        Returns:
            Performance metrics dictionary.
        """
        base_metrics = {
            "total_requests": self._total_requests,
            "avg_response_time_ms": round(getattr(self, "_avg_response_time", 0.0), 2),
            "uptime_seconds": int(time.time() - self._start_time),
            "active_connections": 0,  # Not applicable for Gradio
        }

        # Add component-specific metrics
        component_metrics = {}

        if self.embedding_service:
            try:
                component_metrics["embeddings"] = self.embedding_service.get_metrics()
            except AttributeError:
                component_metrics["embeddings"] = {"status": "running"}

        if self.llm_client:
            try:
                component_metrics["llm"] = self.llm_client.get_metrics()
            except AttributeError:
                component_metrics["llm"] = {"status": "running"}

        if self.rag_pipeline:
            try:
                component_metrics["rag"] = self.rag_pipeline.get_metrics()
            except AttributeError:
                component_metrics["rag"] = {"status": "running"}

        return {
            **base_metrics,
            "components": component_metrics,
        }
