"""Qdrant vector store client for storing and searching tool embeddings."""

import asyncio
import uuid
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from ..config.models import MetaMCPConfig, Tool
from ..embeddings.service import DEFAULT_EMBEDDING_DIMENSION
from ..utils.logging import get_logger


class QdrantVectorStore:
    """Qdrant vector database client for tool embeddings."""

    def __init__(self, config: MetaMCPConfig):
        self.config = config.vector_store
        self.logger = get_logger(__name__)
        self.client: QdrantClient | None = None
        self.tools_collection = f"{self.config.collection_prefix}_tools"
        self.docs_collection = f"{self.config.collection_prefix}_docs"

    @staticmethod
    def _get_tool_point_id(tool_id: str) -> str:
        """Generate a deterministic Qdrant point ID from a tool ID.

        Uses ``uuid5`` (namespace + name) rather than Python's built-in
        ``hash()``, which is salted per-process (``PYTHONHASHSEED``) and
        therefore produced a *different* id for the same tool on every
        restart -- silently duplicating points instead of upserting over
        the previous one.

        Args:
            tool_id: Tool identifier string.

        Returns:
            Deterministic UUID string suitable for use as a Qdrant point ID.
        """
        return str(uuid.uuid5(uuid.NAMESPACE_URL, tool_id))

    async def initialize(
        self,
        dimension: int = DEFAULT_EMBEDDING_DIMENSION,
        create_if_missing: bool = True,
    ) -> None:
        """Initialize Qdrant client and create collections.

        Idempotent: several components (rag pipeline, vector router) share
        one ``QdrantVectorStore`` instance and defensively call this on
        every use. A second call is a no-op once ``self.client`` is set --
        otherwise it would re-run collection checks with whatever default
        ``dimension`` that caller happened to pass, logging spurious
        vector-size-mismatch warnings for non-384-dim setups on every use.

        Args:
            dimension: Vector size for the tools/docs collections, taken
                from the active embedding backend's ``embedding_dimension``.
                Defaults to 384 (the previous hardcoded value) when the
                caller doesn't know the active embedding dimension.
            create_if_missing: When ``False``, only connect -- never create
                collections or emit dimension-mismatch warnings. Read-only
                callers (e.g. ``debug-vector``) use this so inspecting a live
                non-384 index doesn't create empty 384-dim collections.
        """
        if self.client is not None:
            self.logger.debug(
                "Qdrant vector store already initialized, skipping re-initialization"
            )
            return

        self.logger.info("Initializing Qdrant vector store", dimension=dimension)

        try:
            # Create client
            if self.config.url:
                self.client = QdrantClient(url=self.config.url)
            else:
                self.client = QdrantClient(
                    host=self.config.host,
                    port=self.config.port,
                )

            # Test connection
            await self._test_connection()

            # Create collections if they don't exist
            if create_if_missing:
                await self._ensure_collections(dimension)

            self.logger.info(
                "Qdrant vector store initialized",
                host=self.config.host,
                port=self.config.port,
                tools_collection=self.tools_collection,
                docs_collection=self.docs_collection,
                dimension=dimension,
            )

        except Exception as e:
            self.logger.error("Failed to initialize Qdrant", error=str(e))
            raise

    async def _test_connection(self) -> None:
        """Test Qdrant connection."""

        def test():
            return self.client.get_collections()

        collections = await asyncio.get_event_loop().run_in_executor(None, test)
        self.logger.debug(
            f"Qdrant connection successful, found {len(collections.collections)} collections"
        )

    @staticmethod
    def _existing_vector_size(collection_info: Any) -> int | None:
        """Extract the configured vector size from a ``get_collection`` result.

        Handles both the unnamed single-vector config this store creates
        (``VectorParams`` directly) and, defensively, a named-vectors config
        with exactly one entry.

        Args:
            collection_info: Result of ``QdrantClient.get_collection``.

        Returns:
            The configured vector size, or ``None`` if it can't be
            determined unambiguously.
        """
        vectors = collection_info.config.params.vectors
        if isinstance(vectors, dict):
            sizes = {v.size for v in vectors.values()}
            return sizes.pop() if len(sizes) == 1 else None
        return vectors.size

    async def _ensure_collections(self, vector_size: int) -> None:
        """Create collections if they don't exist.

        Args:
            vector_size: Vector size to use for newly-created collections.
                An *existing* collection is never recreated automatically --
                if its configured size doesn't match, a warning is logged
                telling the operator to run
                ``meta-mcp regenerate-embeddings --force``.
        """
        client = self.client
        if client is None:
            raise RuntimeError("Qdrant client is not initialized")

        def create_collection_if_not_exists(collection_name: str) -> None:
            try:
                info = client.get_collection(collection_name)
                existing_size = self._existing_vector_size(info)
                if existing_size is not None and existing_size != vector_size:
                    self.logger.warning(
                        f"Collection {collection_name} has vector size "
                        f"{existing_size}, but the active embedding model "
                        f"produces {vector_size}-dim vectors. Searches and "
                        "upserts against this collection will fail or "
                        "silently misbehave. Run "
                        "`meta-mcp regenerate-embeddings --force` to rebuild "
                        "it with the correct dimension.",
                        collection=collection_name,
                        existing_size=existing_size,
                        active_size=vector_size,
                    )
                else:
                    self.logger.debug(f"Collection {collection_name} already exists")
            except (ResponseHandlingException, UnexpectedResponse) as e:
                # Collection doesn't exist, create it
                if "doesn't exist" in str(e) or "Not found" in str(e):
                    client.create_collection(
                        collection_name=collection_name,
                        vectors_config=models.VectorParams(
                            size=vector_size,
                            distance=models.Distance.COSINE,
                        ),
                    )
                    self.logger.info(f"Created collection: {collection_name}")
                else:
                    # Re-raise if it's a different error
                    raise

        # Tools collection (for tool embeddings)
        await asyncio.get_event_loop().run_in_executor(
            None, create_collection_if_not_exists, self.tools_collection
        )

        # Documents collection (for RAG documentation)
        await asyncio.get_event_loop().run_in_executor(
            None, create_collection_if_not_exists, self.docs_collection
        )

    async def store_tool_embeddings(self, tools: list[Tool]) -> None:
        """Store tool embeddings in Qdrant.

        Args:
            tools: List of tools with embeddings to store.
        """
        if not tools:
            return

        points = []
        for tool in tools:
            if tool.embedding:
                point = models.PointStruct(
                    id=self._get_tool_point_id(
                        tool.id
                    ),  # Use helper method for consistent point ID generation
                    vector=tool.embedding,
                    payload={
                        "tool_id": tool.id,
                        "name": tool.name,
                        "server_name": tool.server_name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                        "usage_count": tool.usage_count,
                        "last_used": tool.last_used,
                    },
                )
                points.append(point)

        if points:

            def upsert_points():
                self.client.upsert(
                    collection_name=self.tools_collection,
                    points=points,
                )

            await asyncio.get_event_loop().run_in_executor(None, upsert_points)

            self.logger.info(
                f"Stored {len(points)} tool embeddings",
                collection=self.tools_collection,
            )

    async def search_similar_tools(
        self,
        query_vector: list[float],
        limit: int = 10,
        score_threshold: float = 0.7,
        server_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search for similar tools using vector similarity.

        Args:
            query_vector: Query embedding vector.
            limit: Maximum number of results to return.
            score_threshold: Minimum similarity score threshold.
            server_filter: Optional server name to filter results.

        Returns:
            List of similar tools with metadata and scores.
        """
        client = self.client
        if client is None:
            raise RuntimeError("Qdrant client is not initialized")

        def search():
            query_filter = None
            if server_filter:
                query_filter = models.Filter(
                    must=[
                        models.FieldCondition(
                            key="server_name",
                            match=models.MatchValue(value=server_filter),
                        )
                    ]
                )

            return client.search(
                collection_name=self.tools_collection,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=limit,
                score_threshold=score_threshold,
                with_payload=True,
            )

        try:
            results = await asyncio.get_event_loop().run_in_executor(None, search)

            similar_tools = []
            for result in results:
                tool_data = {
                    "tool_id": result.payload["tool_id"],
                    "name": result.payload["name"],
                    "server_name": result.payload["server_name"],
                    "description": result.payload["description"],
                    "parameters": result.payload["parameters"],
                    "score": result.score,
                    "usage_count": result.payload.get("usage_count", 0),
                    "last_used": result.payload.get("last_used"),
                }
                similar_tools.append(tool_data)

            # Log search results for debugging
            if similar_tools:
                top_scores = [round(tool["score"], 3) for tool in similar_tools[:5]]
                self.logger.debug(
                    "Vector search completed",
                    query_size=len(query_vector),
                    results_count=len(similar_tools),
                    threshold=score_threshold,
                    top_scores=top_scores,
                )
            else:
                # Get a few results without threshold to see what scores we're getting
                try:
                    no_threshold_results = (
                        await asyncio.get_event_loop().run_in_executor(
                            None,
                            lambda: client.search(
                                collection_name=self.tools_collection,
                                query_vector=query_vector,
                                limit=min(5, limit),
                                with_payload=True,
                            ),
                        )
                    )
                    if no_threshold_results:
                        actual_scores = [
                            round(r.score, 3) for r in no_threshold_results
                        ]
                        self.logger.warning(
                            f"Vector search returned 0 results with threshold {score_threshold}, "
                            f"but found {len(no_threshold_results)} results without threshold. "
                            f"Actual top scores: {actual_scores}"
                        )
                    else:
                        self.logger.warning(
                            "Vector search returned 0 results even without threshold - no tools in collection?"
                        )
                except Exception as e:
                    self.logger.warning(f"Failed to get debug scores: {e}")

                self.logger.debug(
                    "Vector search completed with no results",
                    query_size=len(query_vector),
                    threshold=score_threshold,
                )

            return similar_tools

        except Exception as e:
            self.logger.error("Vector search failed", error=str(e))
            return []

    async def store_document_chunks(
        self,
        chunks: list[dict[str, Any]],
        source: str,
    ) -> None:
        """Store document chunks for RAG.

        Args:
            chunks: List of document chunks with embeddings.
            source: Source identifier for the documents.
        """
        if not chunks:
            return

        points = []
        for i, chunk in enumerate(chunks):
            if "embedding" in chunk:
                point = models.PointStruct(
                    id=str(uuid.uuid4()),
                    vector=chunk["embedding"],
                    payload={
                        "source": source,
                        "text": chunk["text"],
                        "metadata": chunk.get("metadata", {}),
                        "chunk_index": i,
                    },
                )
                points.append(point)

        if points:

            def upsert_points():
                self.client.upsert(
                    collection_name=self.docs_collection,
                    points=points,
                )

            await asyncio.get_event_loop().run_in_executor(None, upsert_points)

            self.logger.info(
                f"Stored {len(points)} document chunks",
                source=source,
                collection=self.docs_collection,
            )

    async def search_documents(
        self,
        query_vector: list[float],
        limit: int = 5,
        score_threshold: float = 0.7,
        source_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search for relevant document chunks.

        Args:
            query_vector: Query embedding vector.
            limit: Maximum number of results to return.
            score_threshold: Minimum similarity score threshold.
            source_filter: Optional source filter.

        Returns:
            List of relevant document chunks.
        """

        def search():
            query_filter = None
            if source_filter:
                query_filter = models.Filter(
                    must=[
                        models.FieldCondition(
                            key="source",
                            match=models.MatchValue(value=source_filter),
                        )
                    ]
                )

            return self.client.search(
                collection_name=self.docs_collection,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=limit,
                score_threshold=score_threshold,
                with_payload=True,
            )

        try:
            results = await asyncio.get_event_loop().run_in_executor(None, search)

            documents = []
            for result in results:
                doc_data = {
                    "text": result.payload["text"],
                    "source": result.payload["source"],
                    "metadata": result.payload.get("metadata", {}),
                    "score": result.score,
                    "chunk_index": result.payload.get("chunk_index", 0),
                }
                documents.append(doc_data)

            self.logger.debug(
                "Document search completed",
                results_count=len(documents),
                threshold=score_threshold,
            )

            return documents

        except Exception as e:
            self.logger.error("Document search failed", error=str(e))
            return []

    async def update_tool_usage(
        self, tool_id: str, usage_count: int, last_used: str
    ) -> None:
        """Update tool usage statistics.

        Args:
            tool_id: Tool identifier.
            usage_count: New usage count.
            last_used: Last used timestamp.
        """

        def update():
            self.client.set_payload(
                collection_name=self.tools_collection,
                payload={
                    "usage_count": usage_count,
                    "last_used": last_used,
                },
                points=[self._get_tool_point_id(tool_id)],
            )

        try:
            await asyncio.get_event_loop().run_in_executor(None, update)
            self.logger.debug("Updated tool usage", tool_id=tool_id)
        except Exception as e:
            self.logger.warning(
                "Failed to update tool usage", tool_id=tool_id, error=str(e)
            )

    async def delete_collection(self, collection_name: str) -> None:
        """Delete a collection.

        Args:
            collection_name: Name of collection to delete.
        """

        def delete():
            self.client.delete_collection(collection_name)

        try:
            await asyncio.get_event_loop().run_in_executor(None, delete)
            self.logger.info(f"Deleted collection: {collection_name}")
        except Exception as e:
            self.logger.error(
                "Failed to delete collection", collection=collection_name, error=str(e)
            )

    async def recreate_tools_collection(self, dimension: int) -> None:
        """Drop and recreate the tools collection at the given vector size.

        Used by ``regenerate-embeddings --force`` to remediate a stale tools
        collection -- one carrying pre-0.2.0 integer-id points or configured
        at the wrong dimension, whose upserts a re-embed would otherwise be
        rejected by. Deletes the collection (best-effort) then creates a fresh
        one at ``dimension``, so the subsequent re-embed writes into a clean,
        correctly-sized collection.

        Args:
            dimension: Vector size for the recreated collection, taken from the
                active embedding backend.

        Raises:
            RuntimeError: If the client is not initialized.
        """
        client = self.client
        if client is None:
            raise RuntimeError("Qdrant client is not initialized")

        await self.delete_collection(self.tools_collection)

        def create() -> None:
            client.create_collection(
                collection_name=self.tools_collection,
                vectors_config=models.VectorParams(
                    size=dimension,
                    distance=models.Distance.COSINE,
                ),
            )

        await asyncio.get_event_loop().run_in_executor(None, create)
        self.logger.info(
            f"Recreated collection {self.tools_collection}",
            collection=self.tools_collection,
            dimension=dimension,
        )

    async def get_collection_info(self) -> dict[str, Any]:
        """Get information about collections.

        Returns:
            Dictionary with collection information.
        """

        def get_info():
            tools_info = self.client.get_collection(self.tools_collection)
            docs_info = self.client.get_collection(self.docs_collection)
            return {
                "tools": {
                    "name": self.tools_collection,
                    "points_count": tools_info.points_count,
                    "vectors_count": tools_info.vectors_count,
                    "status": tools_info.status,
                },
                "docs": {
                    "name": self.docs_collection,
                    "points_count": docs_info.points_count,
                    "vectors_count": docs_info.vectors_count,
                    "status": docs_info.status,
                },
            }

        try:
            return await asyncio.get_event_loop().run_in_executor(None, get_info)
        except Exception as e:
            self.logger.error("Failed to get collection info", error=str(e))
            return {}
