# LM Studio embeddings: dimension mismatch warning + `regenerate-embeddings --force`

**Feature:** Embedding service LM Studio integration + Qdrant collection dimension check (`embeddings/service.py`, `vector_store/qdrant_client.py::_ensure_collections`, `main.py::regenerate_embeddings`)
**Priority:** high
**Type:** integration, regression

## Prerequisites
- Real LM Studio running locally at `http://localhost:1234/v1` with a
  384-dim (or whatever the current fallback `all-MiniLM-L6-v2` produces)
  embedding model loaded initially, then a second, different-dimension
  model (e.g. a 768-dim embedding model) to swap in mid-test
- Qdrant running (Docker or Apple Container) with existing tool embeddings
  already stored under the first model's dimension
- A real child MCP server configured so there are tools to embed

## Test Steps
1. Start `meta-mcp start` (or `serve`) with `embeddings.lm_studio_endpoint:
   "http://localhost:1234/v1"` and `lm_studio_model` matching the
   currently-loaded LM Studio model. Confirm `_initialize_lm_studio` logs
   "LM Studio embedding service connected successfully" with the correct
   `dimension`.
2. Confirm `EmbeddingService.normalize_lm_studio_url` correctly handles all
   three documented endpoint forms — try configuring
   `lm_studio_endpoint` as `http://localhost:1234/v1`,
   `http://localhost:1234/v1/`, and `http://localhost:1234/v1/embeddings`
   in turn, restarting each time, and confirm all three successfully POST
   to `.../v1/embeddings` (check LM Studio's own request log if available).
3. Let the server run long enough to store tool embeddings in Qdrant at
   this dimension.
4. In LM Studio, swap the loaded model for a different-dimension embedding
   model (e.g. 768-dim) and update `lm_studio_model` in the config to match,
   without clearing Qdrant.
5. Restart the server and confirm `_ensure_collections` detects the
   existing collection's vector size doesn't match the new active
   dimension, and logs the warning telling the operator to run
   `meta-mcp regenerate-embeddings --force` (check logs for
   `existing_size`/`active_size` fields).
6. Confirm that, in this mismatched state, vector search / tool selection
   degrades gracefully (returns empty/low-confidence results or a clear
   error) rather than crashing the server.
7. Run `uv run meta-mcp regenerate-embeddings --force` and confirm it:
   clears embeddings on the in-memory tools, clears the on-disk embedding
   cache (`clear_cache`), then successfully re-embeds every discovered tool
   at the new (768) dimension and re-upserts to Qdrant.
8. Restart the server again and confirm vector-search tool selection now
   works correctly and with good-quality results at the new dimension, and
   that the "vector size mismatch" warning no longer appears.
9. Separately, confirm the embedding cache key version bump
   (`CACHE_KEY_VERSION = 2`) actually invalidates stale pre-upgrade cache
   entries: if you have (or can fabricate) an old cache pickle keyed under
   the previous scheme, confirm it's ignored rather than served.

## Expected Result
- LM Studio embeddings work over all three accepted endpoint forms.
- A genuine dimension mismatch is detected and clearly warned about, not
  silently corrupting search results.
- `regenerate-embeddings --force` fully recovers the system at the new
  dimension without requiring a manual Qdrant collection drop.

## Notes
- Automated tests mock the LM Studio HTTP calls and Qdrant client; this is
  the only way to verify the real request/response shape from an actual LM
  Studio instance (model IDs, embedding array shape, batch endpoint
  behavior) and a real dimension-mismatched Qdrant collection.
- Also worth checking `health/dependency_checker.py::check_lm_studio_connectivity`
  and `get_available_models` against the real LM Studio `/v1/models`
  endpoint via `uv run meta-mcp health --output-format json`.
