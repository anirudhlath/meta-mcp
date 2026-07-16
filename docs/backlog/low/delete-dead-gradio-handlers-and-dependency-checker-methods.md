# Delete dead unwired Gradio handlers and dead dependency_checker methods

## Summary
Remove Gradio event-handler methods in `web_ui/gradio_app.py` that are not
wired to any component, and dependency-checker methods in
`health/dependency_checker.py` that are no longer called.

## Context / motivation
After earlier cleanup waves (Tasks 6 and the web-UI auth/dispatch fix), some
handler methods in the Gradio app are defined but never bound to a UI element,
and some `dependency_checker` methods are dead. Dead code obscures the real
surface, invites accidental use, and adds mypy/ruff maintenance burden with no
benefit.

## Acceptance criteria
- Enumerate the unwired Gradio handlers and the uncalled `dependency_checker`
  methods (grep for references; confirm zero call sites).
- Remove them.
- `pytest`, `mypy src/`, `ruff check`, `ruff format` all stay green; no runtime
  references broken.
