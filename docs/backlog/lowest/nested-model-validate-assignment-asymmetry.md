# Nested config-model validate_assignment asymmetry

## Summary
The nested Pydantic config models in `config/models.py` are inconsistent about
`validate_assignment`, so post-construction attribute assignment is re-validated
for some models but not others.

## Context / motivation
Every nested model sets `model_config = ConfigDict(extra="forbid")`, but none
(or only some) enable `validate_assignment=True`. Code paths that mutate config
after load — e.g. `main.py` setting `server_config.web_ui.enabled = False` on
the serve path, or CLI overrides setting `server.port` — bypass validation.
This is currently harmless, but the asymmetry is a latent footgun: an invalid
assigned value would be accepted silently.

## Acceptance criteria
- Decide on a consistent policy (either enable `validate_assignment=True`
  uniformly across nested models, or document the deliberate decision not to).
- If enabled, confirm existing mutation sites still pass (they assign
  correctly-typed values today).
