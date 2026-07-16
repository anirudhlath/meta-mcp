# Make the dimension-mismatch warning accurate for the docs collection

## Summary
`_ensure_collections` (src/meta_mcp/vector_store/qdrant_client.py) emits the "run `meta-mcp regenerate-embeddings --force`" warning for **both** the tools and docs collections, but `--force` only recreates the tools collection. For a dimension-mismatched docs collection the advice is half-true.

## Context / Motivation
The docs collection is populated by the RAG pipeline with random uuid4 point IDs (a different pattern from tools) and is lower-impact, but a user following the warning for the docs collection will see no remediation happen.

## Acceptance Criteria
- The mismatch warning names the affected collection and gives collection-appropriate advice, OR
- `regenerate-embeddings --force` also recreates the docs collection and re-indexes documentation via the RAG pipeline.
- Test covering the chosen behavior.
