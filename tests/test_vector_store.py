"""Unit tests for the Qdrant vector store client.

These tests are pure unit tests: no live Qdrant instance is required. They
cover the deterministic point-id fix (bug: salted ``hash()`` produced a new,
duplicate point on every process restart) and the vector-size wiring / stale
collection warning (bug: vector size was hardcoded to 384 regardless of the
active embedding model).
"""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from qdrant_client.http.exceptions import UnexpectedResponse

from meta_mcp.config.models import MetaMCPConfig
from meta_mcp.vector_store.qdrant_client import QdrantVectorStore


def _not_found_error() -> UnexpectedResponse:
    """Build the exception Qdrant raises when a collection doesn't exist."""
    return UnexpectedResponse(
        status_code=404,
        reason_phrase="Not Found",
        content=b"Collection `test` doesn't exist!",
        headers={},
    )


class TestToolPointIdDeterminism:
    """`_get_tool_point_id` must be a stable UUID, not a salted `hash()`.

    The old implementation was ``abs(hash(tool_id))``; Python salts
    ``hash()`` per-process (``PYTHONHASHSEED``), so the same tool got a
    different point id on every restart, producing a duplicate point instead
    of upserting over the previous one.
    """

    def test_known_answer_uuid5(self):
        """Known-answer: the id is exactly uuid5(NAMESPACE_URL, tool_id)."""
        tool_id = "file-server.read_file"
        expected = str(uuid.uuid5(uuid.NAMESPACE_URL, tool_id))
        assert QdrantVectorStore._get_tool_point_id(tool_id) == expected

    def test_same_input_same_id_across_calls(self):
        """Same tool id must yield the same point id every time (no salt)."""
        tool_id = "web-server.search"
        first = QdrantVectorStore._get_tool_point_id(tool_id)
        second = QdrantVectorStore._get_tool_point_id(tool_id)
        third = QdrantVectorStore._get_tool_point_id(tool_id)
        assert first == second == third

    def test_different_input_different_id(self):
        """Different tool ids must not collide."""
        id_a = QdrantVectorStore._get_tool_point_id("server.tool_a")
        id_b = QdrantVectorStore._get_tool_point_id("server.tool_b")
        assert id_a != id_b

    def test_id_is_a_valid_uuid_string(self):
        """Qdrant requires point ids to be an unsigned int or a UUID string."""
        point_id = QdrantVectorStore._get_tool_point_id("server.tool")
        assert isinstance(point_id, str)
        # Must not raise.
        uuid.UUID(point_id)


class TestVectorSizeWiring:
    """`initialize` must accept the embedding dimension instead of hardcoding 384."""

    @pytest.fixture
    def config(self):
        return MetaMCPConfig()

    @pytest.mark.asyncio
    async def test_creates_new_collection_with_requested_dimension(self, config):
        """A brand-new collection is created with the given vector size."""
        store = QdrantVectorStore(config)

        mock_client = MagicMock()
        mock_client.get_collections.return_value = MagicMock(collections=[])
        mock_client.get_collection.side_effect = _not_found_error()

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient",
            return_value=mock_client,
        ):
            await store.initialize(dimension=768)

        # Both collections should have been created with the 768-dim vector.
        created_sizes = {
            call.kwargs["vectors_config"].size
            for call in mock_client.create_collection.call_args_list
        }
        assert created_sizes == {768}

    @pytest.mark.asyncio
    async def test_default_dimension_is_384_when_unspecified(self, config):
        """Callers that don't pass a dimension keep the old 384 default."""
        store = QdrantVectorStore(config)

        mock_client = MagicMock()
        mock_client.get_collections.return_value = MagicMock(collections=[])
        mock_client.get_collection.side_effect = _not_found_error()

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient",
            return_value=mock_client,
        ):
            await store.initialize()

        created_sizes = {
            call.kwargs["vectors_config"].size
            for call in mock_client.create_collection.call_args_list
        }
        assert created_sizes == {384}

    @pytest.mark.asyncio
    async def test_mismatched_existing_dimension_logs_warning_and_does_not_recreate(
        self, config
    ):
        """An existing collection with the wrong size gets a clear warning,
        not a silent drop-and-recreate.
        """
        store = QdrantVectorStore(config)

        existing_info = MagicMock()
        existing_info.config.params.vectors = MagicMock(size=384)

        mock_client = MagicMock()
        mock_client.get_collections.return_value = MagicMock(collections=[])
        mock_client.get_collection.return_value = existing_info

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient",
            return_value=mock_client,
        ):
            await store.initialize(dimension=768)

        mock_client.create_collection.assert_not_called()
        mock_client.delete_collection.assert_not_called()


class TestInitializeIdempotency:
    """A second `initialize()` call on an already-initialized store must be
    a pure no-op.

    Several components (the RAG pipeline, the vector router) share one
    `QdrantVectorStore` instance and defensively call `initialize()` on
    every use. Without a guard, a second call re-runs `_ensure_collections`
    with whatever default `dimension` that caller happens to pass (384),
    logging a spurious vector-size-mismatch warning on every use for any
    non-384-dim setup.
    """

    @pytest.fixture
    def config(self):
        return MetaMCPConfig()

    @pytest.mark.asyncio
    async def test_second_initialize_call_is_a_noop(self, config):
        store = QdrantVectorStore(config)

        mock_client = MagicMock()
        mock_client.get_collections.return_value = MagicMock(collections=[])
        mock_client.get_collection.side_effect = _not_found_error()

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient",
            return_value=mock_client,
        ) as mock_qdrant_client_cls:
            await store.initialize(dimension=768)

            assert mock_qdrant_client_cls.call_count == 1
            assert mock_client.get_collection.call_count == 2  # tools + docs
            assert mock_client.create_collection.call_count == 2

            # A second call -- even with a different (default) dimension --
            # must not touch the client at all.
            await store.initialize()

        assert mock_qdrant_client_cls.call_count == 1
        assert mock_client.get_collection.call_count == 2
        assert mock_client.create_collection.call_count == 2
        assert mock_client.get_collections.call_count == 1

    @pytest.mark.asyncio
    async def test_initialize_is_a_noop_if_client_preset(self, config):
        """Directly assigning `self.client` (as a shared instance would
        already have) must also short-circuit -- no QdrantClient construction
        or collection calls at all.
        """
        store = QdrantVectorStore(config)
        preset_client = MagicMock()
        store.client = preset_client

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient"
        ) as mock_qdrant_client_cls:
            await store.initialize(dimension=768)

        mock_qdrant_client_cls.assert_not_called()
        preset_client.get_collections.assert_not_called()
        preset_client.get_collection.assert_not_called()


class TestReadOnlyInitialize:
    """`initialize(create_if_missing=False)` connects but never creates.

    `debug-vector` uses this: inspecting a live non-384 index must not emit
    dimension warnings or (worse) create empty 384-dim collections.
    """

    @pytest.fixture
    def config(self):
        return MetaMCPConfig()

    @pytest.mark.asyncio
    async def test_read_only_init_does_not_touch_collections(self, config):
        store = QdrantVectorStore(config)

        mock_client = MagicMock()
        mock_client.get_collections.return_value = MagicMock(collections=[])

        with patch(
            "meta_mcp.vector_store.qdrant_client.QdrantClient",
            return_value=mock_client,
        ):
            await store.initialize(dimension=768, create_if_missing=False)

        # Connection is still tested, but no existence checks or creation.
        mock_client.get_collections.assert_called_once()
        mock_client.get_collection.assert_not_called()
        mock_client.create_collection.assert_not_called()


class TestRecreateToolsCollection:
    """`recreate_tools_collection` drops + recreates at the active dimension.

    Used by `regenerate-embeddings --force` to remediate a stale collection
    (pre-0.2.0 integer point ids, or the wrong vector size).
    """

    @pytest.fixture
    def config(self):
        return MetaMCPConfig()

    @pytest.mark.asyncio
    async def test_recreate_drops_then_creates_at_dimension(self, config):
        store = QdrantVectorStore(config)
        mock_client = MagicMock()
        store.client = mock_client

        await store.recreate_tools_collection(768)

        mock_client.delete_collection.assert_called_once_with(store.tools_collection)
        assert mock_client.create_collection.call_count == 1
        call = mock_client.create_collection.call_args
        assert call.kwargs["collection_name"] == store.tools_collection
        assert call.kwargs["vectors_config"].size == 768

    @pytest.mark.asyncio
    async def test_recreate_without_client_raises(self, config):
        store = QdrantVectorStore(config)
        with pytest.raises(RuntimeError):
            await store.recreate_tools_collection(384)
