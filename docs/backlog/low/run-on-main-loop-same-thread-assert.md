# _run_on_main_loop same-thread assertion

## Summary
Add a guard/assertion to the web-UI `_run_on_main_loop` helper that fails fast
if it is ever called from the main event-loop thread itself.

## Context / motivation
The Gradio dashboard runs in its own thread and marshals coroutines back onto
the server's main asyncio loop via `_run_on_main_loop` (using
`run_coroutine_threadsafe` + `.result()`). If that helper were ever invoked
from the main-loop thread, `.result()` would block the very loop it is waiting
on — a deadlock that manifests as an opaque 60s hang rather than a clear error.
A cheap `threading.get_ident()` assertion makes the misuse obvious.

## Acceptance criteria
- `_run_on_main_loop` raises (or asserts) with a clear message if called on the
  loop's own thread.
- Behavior is unchanged on the normal cross-thread dispatch path.
- Documented in the helper's docstring.
