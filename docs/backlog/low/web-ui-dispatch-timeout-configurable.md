# Make the 60s web-UI dispatch timeout configurable

## Summary
The web UI marshals coroutines onto the main loop with a hardcoded 60-second
timeout. Expose it as a configuration field.

## Context / motivation
`web_ui/gradio_app.py`'s cross-thread dispatch wraps each coroutine with a
fixed 60s timeout. For slow backends (large embedding batches, cold LM Studio
model loads) 60s can be too short; for interactive use it can be too long.
Hardcoding it means the only recourse is editing source. A `WebUIConfig` field
(e.g. `dispatch_timeout_seconds`, default 60) would make it tunable.

## Acceptance criteria
- New `WebUIConfig` field with a default of 60 and `extra="forbid"` preserved.
- Dispatch uses the configured value.
- A test asserts the configured timeout is honored.
- `examples/advanced-config.yaml` documents the new field.
