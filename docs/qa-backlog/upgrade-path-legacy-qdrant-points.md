# Upgrade path from pre-0.2.0: legacy hash-based Qdrant points

**Feature:** Deterministic point-ID migration (`vector_store/qdrant_client.py::_get_tool_point_id`, `main.py::regenerate_embeddings`)
**Priority:** high
**Type:** regression, integration

## Prerequisites
- A pre-0.2.0 build of meta-mcp (checkout the commit just before this
  release, `a05c421`, or an old installed version) with its own
  `./qdrant_storage` populated by running it against real child servers for
  a while, so the tools collection has the old per-process salted-hash
  point IDs (duplicated points across restarts, per the bug description in
  `_get_tool_point_id`'s docstring)
- The ability to inspect Qdrant's collection contents directly (e.g.
  `curl http://localhost:6333/collections/meta_mcp_tools` or the Qdrant
  dashboard) to count points before/after

## Test Steps
1. On the pre-0.2.0 build, start the server against a live Qdrant multiple
   times (start, let it index tools, stop, start again) and confirm via the
   Qdrant collection point count that duplicate points accumulate on each
   restart (reproducing the bug this release fixes) — record the point
   count.
2. Stop the old build. Check out this release (`91d2c04`, `feat/mcp-server-v0.2.0`)
   against the *same* `./qdrant_storage` volume/data — do not wipe it.
3. Run `uv run meta-mcp health` and confirm it detects the running Qdrant
   without errors; note whatever collection info it reports.
4. Start the new server normally (`meta-mcp start` or `serve`) and confirm
   it does not crash on the old duplicated points, but per the "Upgrading
   from before v0.2.0" README note, do not expect vector search quality to
   be correct yet.
5. Run `uv run meta-mcp regenerate-embeddings --force` per the documented
   upgrade step. Confirm it completes successfully against the legacy data
   (clears cache, clears embeddings, re-embeds, re-upserts using the new
   deterministic `uuid5`-based point IDs).
6. Re-check the Qdrant collection's point count: confirm it now equals the
   number of distinct tools (no duplicates), and that restarting the server
   several more times after this does **not** grow the point count further
   (idempotent upsert via deterministic IDs — the core fix).
7. Confirm vector-based tool selection (`find_tools`, or the dashboard's
   Tool Testing tab) now returns sensible, non-duplicated results.

## Expected Result
- The new release runs against genuinely old on-disk Qdrant data without
  crashing.
- After running `regenerate-embeddings --force` once, point counts stop
  growing across restarts and duplicate points from the old hash scheme are
  gone.

## Notes
- This validates a real upgrade scenario end to end (old data + new code +
  the documented migration command), which unit tests for
  `_get_tool_point_id` (deterministic per input) can't reproduce since they
  don't exercise actual pre-existing, duplicated on-disk Qdrant state from
  the old salted-hash scheme.
- If a genuine pre-0.2.0 build isn't available, this can be approximated by
  manually upserting a few points under `hash()`-derived (non-uuid5) IDs for
  the same tool IDs into a test collection, then confirming
  `regenerate-embeddings --force` converges it to one point per tool — but
  a real old-build repro is preferred since it's the actual customer path.
