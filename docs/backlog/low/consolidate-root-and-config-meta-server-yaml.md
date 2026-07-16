# Consolidate root meta-server.yaml vs config/meta-server.yaml

## Summary
Both `./meta-server.yaml` and `./config/meta-server.yaml` ship in the repo and
are both searched by the config loader. The duplication invites drift.

## Context / motivation
`config/loader.py::load_config(None)` searches `config/meta-server.yaml` first,
then `./meta-server.yaml`. Two shipped configs with overlapping purpose means a
change to one can silently diverge from the other, and it is unclear which is
canonical. The shipped-config validation test currently covers both.

## Acceptance criteria
- Decide on a single canonical location (recommend `config/meta-server.yaml`)
  and remove or thin the other (e.g. keep only one, or make the root file a
  documented minimal example).
- README and any docs referencing the removed path are updated.
- `tests/test_shipped_configs.py` still discovers and validates whatever
  remains (its `test_shipped_configs_discovered` asserts `meta-server.yaml`
  exists — update if the canonical file moves).
