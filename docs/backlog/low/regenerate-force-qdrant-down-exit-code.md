# regenerate-embeddings --force should fail loudly when Qdrant is unreachable

## Summary
When Qdrant is down, resilient init leaves `vector_store = None`; `regenerate-embeddings --force` then skips collection recreation silently, prints "Current router doesn't support embedding updates", and exits 0. The documented remediation command reports a confusing message and a success exit code in the exact scenario where it did nothing.

## Context / Motivation
The v0.2.0 fix wave made storage failures during `--force` exit non-zero with a clear message; this remaining branch (vector store never initialized) predates that rigor and is now the visible asymmetry.

## Acceptance Criteria
- `regenerate-embeddings --force` with Qdrant unreachable exits non-zero and prints a message naming the actual cause (vector store unavailable / Qdrant unreachable) with the health-check hint (`meta-mcp health`).
- Test covering the unreachable-Qdrant path.
