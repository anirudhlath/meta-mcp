# Rebrand internal symbols left from the meta-mcp era

## Summary
The mcpdeck rename covered every user-facing surface, but internal symbols keep old spellings: class `MetaMCPServer`, `MetaMCPConfig`, module `src/mcpdeck/server/meta_server.py`, test class `TestMetaMCPServerIntegration`, Dockerfile user `metauser`, and one `mcp-router` docstring in tests/test_health_command.py (~line 234).

## Context / Motivation
All internally consistent — zero runtime or user impact. Pure brand-coherence cleanup; rename them together in one mechanical commit to avoid churn.

## Acceptance Criteria
- `MetaMCPServer` → `MCPDeckServer` (or similar), `MetaMCPConfig` → `MCPDeckConfig`, `meta_server.py` → `deck_server.py` (or `server.py`), test names and docstrings updated.
- No behavior change; all gates green.
