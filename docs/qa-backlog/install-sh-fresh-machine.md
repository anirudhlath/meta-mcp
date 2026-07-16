# `install.sh` on a fresh machine

**Feature:** `install.sh` (dependency install + container runtime setup + printed Claude config snippet)
**Priority:** medium
**Type:** functional, regression

## Prerequisites
- A machine (or clean VM/container) without a prior meta-mcp checkout state
  — at minimum, no existing `claude_desktop_config.json` you'd mind being
  double-checked, and ideally test both with and without Docker/Apple
  Container pre-installed
- `uv` installed (script hard-requires it and exits early otherwise —
  worth verifying that exit path too, see step 1)

## Test Steps
1. **Missing `uv`:** temporarily rename/hide `uv` from PATH, run
   `./install.sh`, confirm it prints the "uv package manager not found"
   error with the install-uv link and exits non-zero (`exit 1`) rather than
   proceeding.
2. Restore `uv`, run `./install.sh` on a machine with Docker available and
   running. Confirm it: runs `uv sync --extra dev` successfully, detects
   Docker, runs `docker-compose pull qdrant` + `docker-compose up -d
   qdrant`, and reports "Installation test passed" (or the "inconclusive"
   fallback message if `meta-mcp health` doesn't fully pass within the
   10s timeout).
3. Confirm the note about Apple Container only appearing on macOS is
   suppressed/shown correctly depending on platform (`uname -s`/`uname -m`
   checks).
4. Confirm the script never writes to
   `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)
   or the Linux equivalent — check the file's mtime/contents are unchanged
   before and after running the script.
5. Confirm the printed JSON snippet at the end matches the real, current
   project directory (`$PROJECT_DIR` from `pwd`) and uses `uv run --project
   $PROJECT_DIR meta-mcp serve --mcp-servers-json /absolute/path/to/your/
   mcp-servers.json` — copy this snippet verbatim into a real
   `claude_desktop_config.json` and confirm it actually launches meta-mcp
   correctly (ties into the Claude Desktop integration QA item).
6. Re-run `./install.sh` a second time (idempotency check) and confirm it
   doesn't error out on "qdrant container already exists" or similar, and
   still prints the correct final snippet.
7. On a machine with neither Docker nor Apple Container available, run
   `./install.sh` and confirm it prints the "No container runtime found"
   guidance (with correct platform-specific install links) and still
   completes the Python dependency install rather than aborting.
8. Confirm the "Useful commands" section at the end lists the right
   commands for whichever runtime was actually selected (Apple vs Docker
   `docker-compose ps` vs neither).

## Expected Result
- `install.sh` correctly detects available tooling on each of the three
  runtime scenarios (Docker / Apple Container / neither), never mutates the
  user's Claude Desktop config, and always ends with an accurate,
  copy-pasteable MCP config snippet using the real project path.

## Notes
- No automated test drives the actual shell script end to end (it shells
  out to `docker-compose`, `uv sync`, and real container tooling); this is
  purely a manual/script-execution check.
- Worth running once on Linux and once on macOS if both are available,
  since several branches are platform-conditional (`PLATFORM`/`ARCH`
  checks).
