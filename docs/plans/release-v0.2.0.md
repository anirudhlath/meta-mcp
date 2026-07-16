# Plan: meta-mcp v0.2.0 — implement the MCP surface and fix all release blockers

## Context

meta-mcp (repo: `/Users/anirudhlath/code/meta-mcp/meta-mcp`, package `meta_mcp`, script `meta-mcp`) is an MCP router: it spawns child MCP servers (south-bound, hand-rolled JSON-RPC-over-stdio in `child_servers/`), embeds their tools (Qdrant + sentence-transformers/LM Studio), and selects relevant tools via vector/LLM/RAG strategies (`routing/`). A Gradio dashboard lives in `web_ui/`.

**The north-bound MCP interface (what Claude Desktop/Code connects to) has never existed.** `MetaMCPServer.run()` initializes everything then blocks on a shutdown event; nothing imports the `mcp` SDK; `server_wrapper.py` crashes on `from meta_mcp.cli import app` (no such module). A full review (2026-07-15) also verified ~15 concrete bugs, listed per task below.

## Global constraints (bind every task)

- Python 3.11+, `uv` for everything: `uv run pytest`, `uv run ruff check src/ tests/`, `uv run ruff format src/ tests/`, `uv run mypy src/` — **all four must pass after every task.** mypy currently passes with zero errors; keep it that way (config comes from `.mypy.ini`).
- The installed `mcp` SDK is **1.9.4** (pinned in uv.lock). Verified imports: `from mcp.server.lowlevel import Server`, `from mcp.server.stdio import stdio_server`, `import mcp.types` (`Tool` fields: name, description, inputSchema, annotations; `TextContent` exists). Code against the installed version — check `.venv` when unsure, do not guess newer APIs.
- Existing internal API (verified): `meta_mcp.config.models.Tool` has `id` (format `"{server}.{tool}"`), `name`, `server_name`, `description`, `parameters` (dict, JSON schema). `MetaMCPServer.list_tools() -> list[Tool]`, `MetaMCPServer.select_tools_for_context(query: str, context: dict | None) -> list[Tool]`, `MetaMCPServer.call_tool(tool_name: str /* "server.tool" */, arguments: dict) -> dict`.
- MCP tool names must match `^[a-zA-Z0-9_-]{1,64}$` — dots are illegal. Public namespacing convention for this project: `{server_name}__{tool_name}` (double underscore), sanitize non-conforming chars to `-`.
- TDD: write the failing test first, watch it fail, implement, watch it pass. Tests live in `tests/`, use pytest + pytest-asyncio (asyncio_mode=auto). Do NOT modify `tests/conftest.py` unless the task says so.
- Follow existing code style: StructuredLogger via `meta_mcp.utils.logging.get_logger`, double quotes, line length 88.
- Commit at the end of the task with a clear message. Do not push.
- Do not touch files outside the task's stated scope.

## Task 1: MCP stdio server (the core feature)

**Goal:** `meta-mcp serve` runs a real MCP server over stdio that Claude Desktop/Code can connect to.

Create `src/meta_mcp/server/mcp_stdio.py`:
- `class MCPStdioServer` wrapping a `MetaMCPServer` instance, using `mcp.server.lowlevel.Server` named `"meta-mcp"` and `mcp.server.stdio.stdio_server()`.
- `list_tools` handler: map every `Tool` from `meta_server.list_tools()` to `mcp.types.Tool(name=f"{server_name}__{name}" (sanitized), description=..., inputSchema=tool.parameters or {"type": "object", "properties": {}})`.
- `call_tool` handler: reverse-map `server__tool` → the internal `"{server}.{tool}"` id, delegate to `meta_server.call_tool(...)`, return the result as `[mcp.types.TextContent(type="text", text=json.dumps(result, default=str))]`. Unknown tool or child failure → raise a clear error (the SDK converts it to a JSON-RPC error).
- One built-in meta tool `find_tools` (always listed first): inputSchema `{query: string (required), max_results: integer (optional)}`. Runs `meta_server.select_tools_for_context(query)` and returns a JSON list of `{name (public namespaced), description, server}` — this is the "intelligent tool selection" feature, usable by any MCP client.
- `run()` method: `async with stdio_server() as (read, write): await self.server.run(read, write, self.server.create_initialization_options())`.

Wire into `src/meta_mcp/main.py` as a new typer command `serve`:
- Options: `--config/-c`, `--mcp-servers-json`, `--log-level` (default INFO), `--setup/--no-setup` (default `--no-setup`; when `--setup`, reuse the existing `auto_setup()` machinery).
- **stdout is sacred in serve mode** — it carries JSON-RPC. All human output must go to stderr: use `Console(stderr=True)` for any rich output on the serve path, and configure logging so the console handler writes to stderr (adjust `utils/logging.py` `setup_logging` to accept/route console output to stderr — check how it currently builds handlers, make stderr the default for the console handler or add a parameter; file logging unchanged).
- serve flow: load config (`config.web_ui.enabled` stays as configured; web UI on a background thread is fine — Gradio already uses `prevent_thread_lock=True`), construct `MetaMCPServer`, `await initialize()`, then run the stdio loop; on EOF/exit call `await shutdown()`.

**Resilient initialization** (edit `src/meta_mcp/server/meta_server.py::initialize`): failures of embedding service, vector store, LLM client, or RAG pipeline must be caught, logged as warnings, and leave that component `None` — the server must still come up and expose child tools (verify `select_tools_for_context` and the routers degrade to returning `available_tools[:max_tools]` when routing_engine is None or errors; `RoutingEngine.initialize` may need a guard for None components — check `routing/base.py`). Child-manager init failure for one child must not kill the others (check `child_servers/manager.py` behavior; fix only if a single bad child aborts initialize). Web UI start failure must be non-fatal.

Delete `src/meta_mcp/server_wrapper.py` (broken since inception: imports nonexistent `meta_mcp.cli`; its Qdrant-autostart job is covered by `--setup`).

**Tests** (`tests/test_mcp_stdio.py`, new; plus a stub child in `tests/fixtures/stub_child_server.py`):
- Stub child: ~50-line asyncio stdin/stdout JSON-RPC responder handling `initialize` (respond protocolVersion "2024-11-05"), `notifications/initialized`, `tools/list` (one tool `echo` with a simple schema), `tools/call` (echoes arguments back). The existing `ChildServerClient._handshake` in `child_servers/client.py` defines the exact frames — read it first.
- Unit tests: name mapping/sanitization round-trip; find_tools schema; call_tool unknown-name error.
- E2E (marked `integration`): use the mcp SDK client (`mcp.client.stdio.stdio_client` + `mcp.client.session.ClientSession`) to spawn `uv run meta-mcp serve --no-setup --mcp-servers-json <tmp json pointing at the stub child>` with a minimal config (web_ui disabled, no Qdrant running — resilient init must carry it), then: `initialize` succeeds, `list_tools` shows `find_tools` + `stub__echo`, `call_tool("stub__echo", {...})` returns the echo. This test is the proof the product works; it must pass without Docker/Qdrant.

## Task 2: CLI correctness (main.py only)

1. **Top-level options**: in `main_uvx`, if `sys.argv[1:]` is non-empty and `sys.argv[1]` starts with `-` and is not one of `--help`, `-h`, `--install-completion`, `--show-completion`, insert `"start"` at `sys.argv[1]` so documented invocations like `meta-mcp --config x.yaml --web-ui` work. Keep bare no-arg behavior unchanged.
2. **`regenerate-embeddings`**: fix nonexistent attributes — `server.child_server_managers` → `server.child_manager` (a single manager; get tools via `await server.child_manager.get_all_tools()` or `server.available_tools` after initialize — read the manager to pick the right one), `server.tool_router` → the vector router (`server.routing_engine.routers.get("vector")`), `server.cleanup()` → `server.shutdown()`. The command must run end-to-end against an initialized server (it may still require Qdrant at runtime; it just must not crash on attribute errors).
3. Remove the dead `config.value if hasattr(config, "value")` OptionInfo dances (lines ~69, ~94) — typer passes plain values.
4. Remove the fake `--reload` flag and `run_with_reload` (prints "not yet implemented"); `run` should not advertise capabilities that don't exist.
- Tests: extend `tests/` with CLI tests using `typer.testing.CliRunner` where practical (argv shim: invoke `main_uvx` with patched `sys.argv` and assert it routes to `start` — mock `_start_server`). Cover: `--config` top-level routes to start; `--help` still shows help.

## Task 3: child server robustness (child_servers/ + shutdown path)

1. **Drain stderr**: children are spawned with `stderr=PIPE` (`manager.py:74`) but nobody reads it → 64KB pipe-buffer deadlock. Add a background task per child that reads stderr lines and logs them at debug/info with the child's name; cancel it on stop.
2. **No orphan on failed init**: in `manager.py` (~110-122), if `client.initialize()` raises after the process spawned, terminate the process (reuse `_stop_server` escalation if practical) and cancel the client's `_read_task`.
3. **Respond to pings**: in `client.py` `_read_responses`/message dispatch (~306), a message with `id` AND `method` is a server→client REQUEST, not a response. Reply to `"ping"` with an empty result `{"jsonrpc":"2.0","id":...,"result":{}}`; reply to other requests with JSON-RPC error -32601 method-not-found. Currently these are misread as unknown responses and dropped.
4. **Shutdown after partial init**: `meta_server.py::shutdown` returns early when `not self._running`, so children spawned during a failed `initialize()` are never cleaned up. Make shutdown clean up whatever components exist regardless of `_running`.
- Tests in `tests/test_child_manager.py` (extend): stderr-noisy stub child doesn't deadlock tool calls; failed-handshake child gets terminated (no zombie pid); ping request gets a response (unit-test the dispatch with a fake stream if simpler).

## Task 4: embeddings + vector store correctness

Files: `src/meta_mcp/embeddings/service.py`, `src/meta_mcp/vector_store/qdrant_client.py`. Do NOT touch `config/models.py`.

1. **LM Studio URL join bug**: client is built with `base_url=lm_studio_endpoint` where the shipped endpoint is `http://localhost:1234/v1/embeddings`, then posts to `"/embeddings"` → httpx joins to `/v1/embeddings/embeddings` → 404 → LM Studio silently disabled. Fix: normalize — accept endpoints ending in `/v1`, `/v1/`, or `/v1/embeddings` and always post to exactly `{root}/v1/embeddings` (or use no base_url and post the full normalized URL). Unit-test the normalization for all three input shapes.
2. **Deterministic point IDs**: `_get_tool_point_id` uses `abs(hash(tool_id))` — salted per process → duplicate points on every restart. Replace with `str(uuid.uuid5(uuid.NAMESPACE_URL, tool_id))` (Qdrant accepts UUID string ids). Update all usages (upsert ~145, usage update ~395).
3. **Vector size from the embedding service, not hardcoded 384**: `EmbeddingService` knows its active model; expose `embedding_dimension` (LM Studio nomic = 768, all-MiniLM-L6-v2 = 384 — after init, embed a probe string or read model config to set it). `QdrantVectorStore.initialize` currently hardcodes 384 for both collections — accept the dimension as a parameter (wire it in `meta_server.initialize` where both services exist). If an existing collection's dimension mismatches the active embedding dimension, log a clear warning telling the user to run `meta-mcp regenerate-embeddings --force` (do not silently recreate).
4. **Cache poisoning**: `_get_cache_key` keys by the LM Studio model whenever the client exists, but per-call fallback stores the fallback model's vector under that key. Key every cache entry by the model that actually produced the embedding.
- Tests: extend `tests/test_embedding_service.py` (URL normalization, cache keying under simulated LM Studio failure) and add point-id determinism test (same input → same id across calls; uuid5 known-answer).

## Task 5: web UI fixes (web_ui/ only)

1. **Cross-event-loop bug (the big one)**: sync Gradio handlers call `asyncio.run(...)` on coroutines touching main-loop objects (child processes, httpx clients) → `RuntimeError: attached to a different loop`. Fix: `GradioWebInterface.start()` runs on the main loop — capture `self._main_loop = asyncio.get_running_loop()` there; every handler replaces `asyncio.run(coro)` with `asyncio.run_coroutine_threadsafe(coro, self._main_loop).result(timeout=60)`. Audit ALL `asyncio.run` sites in `gradio_app.py` (~lines 837, 970, 1045, 1259, 1290 + any others).
2. **Auth**: `WebUIConfig.auth_enabled/username/password` exist but `app.launch()` never passes `auth=`. Wire it: when `auth_enabled` and username and password are set, pass `auth=(username, password)`; if `auth_enabled` but credentials missing, log an error and refuse to start the UI (fail closed).
3. Dropdown population bug (~811-830): tool-selection results must update the execute dropdown via `gr.update(choices=...)`.
4. `Console(file=open("/dev/null","w"))` per health-click leaks fds (~1305) — use `io.StringIO()` or one shared console.
5. **Delete dead code**: `src/meta_mcp/web_ui/app.py` (FastAPI `WebInterface`, never instantiated, `start()` doesn't even serve) and the empty `src/meta_mcp/web_ui/api/` package. `tests/test_web_api.py` tests this dead code — replace it with tests that exercise what actually ships: unit tests for the gradio interface's handler helpers (cross-loop dispatch called with the captured loop (mock), auth wiring passes `auth=` to launch (mock `app.launch`), dropdown returns `gr.update`). Keep total test count meaningful, not padded.

## Task 6: health package fixes + dead module removal

1. **Exit code**: `mcp-router health` exits 0 in text mode despite failures — `main.py` reads `result["summary"]["issues_found"]` but text mode returns the summary dict directly. Fix in `health/checker.py`: make `run_health_check` always return a dict containing a `"summary"` key (same shape in both output formats). Do not change main.py (Task 2 owns it; the contract fix belongs here).
2. `dependency_checker.py:73,110`: `endpoint.rstrip("/v1")` strips a character set, mangling hosts (`:8081/v1` → `:808`). Replace with proper suffix handling (`removesuffix("/embeddings")`, `removesuffix("/v1")` after normalizing trailing slash) so the LM Studio health probe hits `{root}/v1/models`.
3. `checker.py:131`: `Path(config.logging.file)` crashes when `logging.file` is null — guard for None (skip the file-system check for log dir).
4. Fallback-model cache check looks in `cache_dir/sentence-transformers/<model>` but sentence-transformers actually downloads to `~/.cache` (service ignores cache_dir — that's Task 4's file; here just make the health check look in BOTH the configured cache_dir and the real default (`~/.cache/huggingface` / `~/.cache/torch/sentence_transformers` — verify empirically what sentence-transformers 4.x uses) so it stops reporting false "not cached").
5. **Delete** `src/meta_mcp/health.py` (shadowed dead module) and `src/meta_mcp/config/dynamic.py` (never imported; its `QDRANT_HOST` env contract died with server_wrapper). Grep for references first (scripts/, Dockerfile, docs) and clean those up.
- Tests: `tests/test_health_command.py` — add: text-mode result contains `summary.issues_found`; rstrip replacement handles `http://host:8081/v1`, `.../v1/embeddings`, trailing slashes; Path(None) guard.

## Task 7: config, packaging, deployment hygiene

1. `config/meta-server.yaml:36` → `host: localhost` (delete the 192.168.64.4 relic). `config/meta-server-apple.yaml` → replace hardcoded `192.168.64.2` with `localhost` + comment explaining Apple Container users should set the container IP via `vector_store.host` (or url). Check remaining `config/*.yaml` for other machine-specific relics (`auto-detect.yaml` has a literal `host: "auto-detect"` no code interprets — delete that file; grep docs/scripts for references).
2. **Examples tell the truth**: `examples/simple-config.yaml` and `examples/advanced-config.yaml` use dozens of nonexistent fields silently ignored. Rewrite both against the real Pydantic models (`config/models.py`), demonstrating real fields only. Then set `extra="forbid"` on ALL nested config models so bogus fields fail validation loudly, and ensure every shipped YAML in `config/` + `examples/` + root `meta-server.yaml` passes `uv run meta-mcp validate-config <file>` — add a parametrized test that validates every shipped yaml.
3. `pyproject.toml`: version → `0.2.0`; remove the unused `web` optional extra (jinja2/aiofiles imported nowhere); remove `websockets` if grep shows it unused in src/ (legacy of the never-built websocket transport — verify); keep `mcp` (now genuinely used). Add `[tool.hatch.build.targets.sdist]` exclude for `.claude/`, `docs/qa-backlog`, plan docs. Delete stray `src/__init__.py`. Delete stale `dist/` artifacts (untracked). Update `.github/workflows/ci.yml` if it references `--extra web` (it does) — drop that flag.
4. `Dockerfile`: HEALTHCHECK curls `/health` which Gradio doesn't serve — change to `curl -f http://localhost:8080/` ; the CMD must bind the web UI to `0.0.0.0` inside the container (pass `--host 0.0.0.0` or config); verify the CMD's subcommand matches the real CLI (use `start --no-setup` since compose provides Qdrant). `docker-compose.yml`: the meta-mcp service is fully commented out — either restore a working service block (build: ., depends_on qdrant, QDRANT host env → but config has no env override... simplest: mount a config with `vector_store.host: qdrant`) or delete the commented block and document compose as Qdrant-only. Prefer the working service block; a `config/docker.yaml` shipped for this purpose keeps it honest.
5. `uv lock` after pyproject changes; `uv run pytest` etc. all green.

## Task 8: documentation truth pass

Rewrite `README.md` (keep the good mermaid diagram, update to reality):
- Quickstart: `uvx --from git+https://github.com/anirudhlath/meta-mcp meta-mcp` for the dashboard/start path; new **"Use with Claude Desktop / Claude Code"** section showing real client config JSON using `meta-mcp serve` (uvx --from git+… + args `["serve", "--mcp-servers-json", "…"]`), stating stdout discipline and `--setup` behavior.
- Document the `find_tools` meta-tool and the `server__tool` namespacing.
- Top-level flags now work (Task 2) — keep examples consistent with what parses.
- Fix known lies: `pip install uvx` → `pipx install uv`; uvx-running-npm-packages examples → `npx`; remove "auto-creates Claude config" claim unless true; prerequisites (Docker/Apple Container for Qdrant; LM Studio optional).
`DEPLOYMENT.md`: rewrite the parts that reference dead things (server_wrapper, meta-mcp health --json, curl :3456/health, tar-up-the-repo instructions) or fold the useful content into README and delete the file — judge by what remains.
Write a fresh `CLAUDE.md` (project-level, concise): dev commands (uv sync/test/lint/mypy), architecture map (real filenames), the serve-vs-start distinction, stdout rule for serve path, test markers. No aspirational content.
Also update `scripts/start-meta-mcp.sh` and `install.sh` if they reference deleted things (server_wrapper, dynamic config); `install.sh` must merge into `claude_desktop_config.json` rather than overwrite, or be simplified to print instructions (choose simpler: print the JSON snippet and instructions; destructive overwrite is a bug).

## Verification (after all tasks)

1. All four gates green.
2. E2E: with Docker+Qdrant up, `meta-mcp serve` + SDK client + a real child server (`npx @modelcontextprotocol/server-everything` or the stub) — list/call round-trip. Without Docker: serve still comes up (resilient init) and lists child tools.
3. `uv build` + `twine check`; wheel contains no `health.py`/`app.py`/`server_wrapper.py`/`dynamic.py`; sdist has no `.claude/`.
4. Final whole-branch code review; fix wave; /simplify pass; QA backlog generation for manual-test items.
