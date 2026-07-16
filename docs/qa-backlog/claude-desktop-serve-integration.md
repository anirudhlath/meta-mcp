# Claude Desktop / Claude Code integration via `meta-mcp serve`

**Feature:** MCP stdio server (`meta-mcp serve`) consumed by a real MCP client
**Priority:** critical
**Type:** e2e

## Prerequisites
- Claude Desktop installed (or Claude Code with `.mcp.json` support)
- `uv`/`uvx` installed and on PATH
- A real child MCP server config, e.g. `mcp-servers.json`:
  ```json
  {
    "mcpServers": {
      "fetch": { "command": "uvx", "args": ["mcp-server-fetch"] }
    }
  }
  ```
- This repo pushed/available at a git URL reachable by `uvx --from git+...`,
  OR use the local-checkout variant (`uv run --project /path/to/meta-mcp`)
  documented in the README

## Test Steps
1. Add the exact snippet from the README "Use with Claude Desktop / Claude
   Code" section to `claude_desktop_config.json` (macOS:
   `~/Library/Application Support/Claude/claude_desktop_config.json`) or to
   a project's `.mcp.json` for Claude Code:
   ```json
   {
     "mcpServers": {
       "meta-mcp": {
         "command": "uvx",
         "args": [
           "--from", "git+https://github.com/anirudhlath/meta-mcp",
           "meta-mcp", "serve",
           "--mcp-servers-json", "/absolute/path/to/mcp-servers.json"
         ]
       }
     }
   }
   ```
2. Fully restart Claude Desktop (quit and relaunch, not just close the
   window) / restart Claude Code.
3. Open a new conversation and check the MCP/tools indicator shows
   `meta-mcp` connected with tools available (look for `find_tools` and
   `fetch__fetch` in the tool list, per the `{server}__{tool}` namespacing
   in `server/mcp_stdio.py::public_tool_name`).
4. Ask Claude to call `find_tools` with a natural-language query (e.g. "fetch
   a URL") and confirm it returns a JSON list of relevant tools.
5. Ask Claude to invoke the namespaced tool directly (e.g. `fetch__fetch`)
   with real arguments and confirm the child server executes it and returns
   a result back through Claude Desktop's UI.
6. Check Claude Desktop's MCP log (Settings > Developer, or the app's log
   directory) for any stray stdout writes from meta-mcp — there should be
   none, since `serve` reserves stdout for JSON-RPC only.

## Expected Result
- meta-mcp appears connected in the client's MCP server list with no startup
  errors.
- `find_tools` and namespaced child tools are visible and callable from a
  real conversation, not just a stub/test client.
- No JSON-RPC framing errors or "server disconnected" issues caused by
  stray output on stdout.

## Notes
- This exercises the actual process-supervisor behavior of a production MCP
  client (restart-on-crash, stdio pipe handling), which the automated
  no-infra E2E test (stub child server + SDK client) cannot cover.
- Also spot check `uvx --from git+https://github.com/anirudhlath/meta-mcp
  meta-mcp serve --help` resolves and runs from a clean environment with no
  local checkout (validates the packaging/entry-point wiring end to end).
- If `uvx` install-from-git is slow/flaky in CI-like conditions, note the
  first-run latency (git clone + dependency resolution) since Claude
  Desktop may have a startup timeout for MCP servers.
