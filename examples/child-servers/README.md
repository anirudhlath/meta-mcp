# Example Child Server Configurations

This directory documents real `child_servers` YAML entries for MCP servers that
the Meta MCP Server can manage as subprocesses. Every example below uses only
fields that actually exist on `ChildServerConfig`
(`src/meta_mcp/config/models.py`), which sets `model_config =
ConfigDict(extra="forbid")` — an unknown field (e.g. a `description:` key)
fails validation, it does not get silently ignored.

Validate any snippet you copy by dropping it into a config's `child_servers:`
list and running:

```bash
uv run meta-mcp validate-config path/to/your-config.yaml
```

## `ChildServerConfig` fields

| Field           | Type                  | Required | Notes                                              |
| --------------- | --------------------- | -------- | --------------------------------------------------- |
| `name`          | string                | yes      | Unique server name                                  |
| `command`       | list of strings       | yes      | Argv used to launch the child server                |
| `env`           | map of string→string  | no       | Environment variables passed to the child process   |
| `documentation` | string or null        | no       | Path to a docs file indexed by the `rag` strategy   |
| `enabled`       | bool (default `true`) | no       | Whether the server is started                       |

There is no `description` field on this model.

## Real, runnable servers

### npm-distributed servers — run via `npx -y`

These are published to the npm registry, not PyPI, so they cannot be run with
`uvx`.

```yaml
- name: "filesystem-tools"
  command: ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/path/to/directory"]
  enabled: true

- name: "memory-tools"
  command: ["npx", "-y", "@modelcontextprotocol/server-memory"]
  enabled: true

- name: "github-tools"
  command: ["npx", "-y", "@modelcontextprotocol/server-github"]
  enabled: true
  env:
    GITHUB_PERSONAL_ACCESS_TOKEN: "${GITHUB_TOKEN}"
```

### PyPI-distributed servers — run via `uvx`

```yaml
- name: "web-tools"
  command: ["uvx", "mcp-server-fetch"]
  enabled: true

- name: "git-tools"
  command: ["uvx", "mcp-server-git"]
  enabled: true

- name: "time-tools"
  command: ["uvx", "mcp-server-time"]
  enabled: true
```

`uvx <package>` downloads the package into an ephemeral environment and runs
it in one step — there is no separate `uvx install` subcommand.

## Adding documentation for the `rag` strategy

```yaml
- name: "filesystem-tools"
  command: ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/workspace"]
  enabled: true
  documentation: "docs/tools/filesystem.md"
```

`docs/tools/filesystem.md` in this repo is a real example of the kind of tool
documentation the `rag` routing strategy chunks and indexes.

## Environment variables

`${VAR}` references in `env` (and anywhere else in the YAML) are expanded from
the parent process environment at load time — see `expand_env_vars` in
`src/meta_mcp/config/loader.py`.

```yaml
- name: "github-tools"
  command: ["npx", "-y", "@modelcontextprotocol/server-github"]
  enabled: true
  env:
    GITHUB_PERSONAL_ACCESS_TOKEN: "${GITHUB_TOKEN}"
```

## Writing your own child server

The Meta MCP Server manages child servers purely as subprocesses speaking MCP
over stdio (JSON-RPC, newline-framed) — it does not depend on any particular
SDK or language. To write one:

- Read the official MCP documentation: <https://modelcontextprotocol.io>
- Use an official SDK, e.g. the Python SDK
  (<https://github.com/modelcontextprotocol/python-sdk>) or the TypeScript SDK
  (<https://github.com/modelcontextprotocol/typescript-sdk>).
- For a minimal, dependency-free reference of the exact protocol a child
  server must speak (`initialize`, `notifications/initialized`,
  `tools/list`, `tools/call`, `resources/list`), read
  `tests/fixtures/stub_child_server.py` in this repo — it is a real,
  hand-written stdio JSON-RPC server used by the test suite.

Once your server runs standalone, point `command` at it:

```yaml
- name: "custom-server"
  command: ["python", "my_server.py"]
  enabled: true
```

## Health checks

When running under `meta-mcp start` or `meta-mcp run`, the server owns a
background loop (`MetaMCPServer._health_check_loop`) that calls
`ChildServerManager.health_check()` every 30 seconds; a dead child process is
restarted automatically (`ChildServerManager.restart_server`).

## Troubleshooting

**Server won't start:** run the `command` list directly in a shell first —
most failures (missing binary, bad args, missing env var) reproduce outside
Meta MCP Server too.

**Tools not found:** confirm the server is `enabled: true` and check
`meta-mcp` logs for the child's stderr output; a child that fails its
`initialize` handshake exposes no tools.
