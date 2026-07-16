# SetupManager subprocess stdout sweep

## Summary
Audit every subprocess spawned by `health/setup_manager.py` (and anything it
calls) to guarantee none of them inherit our process stdout (fd 1). On the
`meta-mcp serve --setup` path, leaked child stdout would corrupt the JSON-RPC
channel.

## Context / motivation
`_serve_stdio` wraps `auto_setup()` in `contextlib.redirect_stdout(sys.stderr)`,
but that only reassigns Python's `sys.stdout` object — it does **not** stop a
spawned subprocess from writing directly to the inherited fd 1. `SetupManager`
shells out to a container runtime (Docker / Apple Container) and to Qdrant
setup; if any of those calls inherit stdout, their output lands on the
JSON-RPC channel a client is reading, breaking the session. This is latent
today because most users run `serve` with the default `--no-setup`, but it is a
real corruption risk the moment `serve --setup` is used.

## Acceptance criteria
- Every `subprocess.*` / `asyncio.create_subprocess_*` call in
  `setup_manager.py` (and helpers it invokes) explicitly directs child stdout
  away from fd 1 (`stdout=PIPE`/`DEVNULL`, or captured), never inherited.
- A test (or a documented manual QA step) confirms `serve --setup` keeps
  stdout free of non-JSON-RPC bytes.
- No regression to the human-readable setup output on the `start` path.
