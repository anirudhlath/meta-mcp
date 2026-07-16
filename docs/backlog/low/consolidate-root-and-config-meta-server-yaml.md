# Consolidate root mcpdeck.yaml vs config/meta-server.yaml

## Summary
Both `./mcpdeck.yaml` (root, renamed from `./meta-server.yaml` in the
meta-mcp -> mcpdeck rename) and `./config/meta-server.yaml` ship in the repo
and are both searched by the config loader. The duplication invites drift.

## Context / motivation
`config/loader.py::load_config(None)` searches the new mcpdeck-branded paths
first (`config/mcpdeck.yaml`, `./mcpdeck.yaml`), then falls back to the
legacy `config/meta-server.yaml`, `./meta-server.yaml` paths for existing
installs. Multiple shipped configs with overlapping purpose means a change to
one can silently diverge from the others, and it is unclear which is
canonical. The shipped-config validation test currently covers all of them.

## Acceptance criteria
- Decide on a single canonical location (recommend `config/mcpdeck.yaml`)
  and remove or thin the others (e.g. keep only one, or make the root file a
  documented minimal example). Retiring the `meta-server.yaml`-named legacy
  fallback paths entirely is a separate, deliberate breaking change -- not
  in scope here.
- README and any docs referencing the removed path are updated.
- `tests/test_shipped_configs.py` still discovers and validates whatever
  remains (its `test_shipped_configs_discovered` asserts `mcpdeck.yaml`
  exists — update if the canonical file moves).
