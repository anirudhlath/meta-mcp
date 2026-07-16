# Apple Container runtime path (`--setup` without Docker on Apple Silicon)

**Feature:** Container-runtime auto-detection + Apple Container Framework setup (`health/setup_manager.py`, `scripts/setup-apple-container.sh`, `scripts/qdrant-apple-container.sh`)
**Priority:** medium
**Type:** integration

## Prerequisites
- An Apple Silicon Mac (M1/M2/M3) with Docker **not** installed/running (or
  temporarily stopped), so detection genuinely falls through to Apple
  Container
- Apple's `container` CLI installed per `docs/apple-container-setup.md`
  (built from https://github.com/apple/container, on PATH)
- Ports 6333/6334 free

## Test Steps
1. Confirm `docker info` fails/is unavailable and `command -v container`
   succeeds, so both `install.sh`'s and `SetupManager`'s runtime detection
   have only one real option.
2. Run `./install.sh` from a clean checkout and confirm it prints "Apple
   Container Framework detected" / "Selected runtime: Apple Container
   Framework", then actually runs `./scripts/setup-apple-container.sh`
   followed by `./scripts/qdrant-apple-container.sh start` (not just Docker
   commands it silently no-ops on this platform).
3. Once install.sh completes, run `./scripts/qdrant-apple-container.sh
   status` directly and confirm Qdrant is actually running under Apple
   Container (not confused with a leftover Docker container from a prior
   run).
4. Run `./scripts/get-qdrant-ip.sh` and confirm it returns a real reachable
   IP; `curl http://<that-ip>:6333/collections` succeeds.
5. Run `uv run meta-mcp run --config config/meta-server-apple.yaml
   --web-ui` and confirm the server initializes the vector store against
   that IP/host without falling back to "no Qdrant" resilient-init warnings.
6. Separately, run `uv run meta-mcp serve --setup --mcp-servers-json
   mcp-servers.json` on this same machine (Docker still down) and confirm
   `--setup`'s call into `SetupManager.setup_container_runtime()` +
   `setup_qdrant()` picks Apple Container the same way, without hanging or
   erroring, and that stdout stays clean of the setup output (it must all
   land on stderr per the `serve` stdout-is-JSON-RPC-only contract in
   `_serve_stdio`).
7. Run `./scripts/qdrant-apple-container.sh stop` and `... clean`, confirm
   full teardown, then re-run step 2 to check the setup is idempotent
   (re-running `install.sh`/setup scripts doesn't error on "already exists").

## Expected Result
- On a Docker-less Apple Silicon Mac, both `install.sh` and `meta-mcp
  ...--setup` correctly select and drive the Apple Container path end to
  end, and Qdrant becomes reachable and usable by the server.
- `meta-mcp serve --setup` keeps this entire setup sequence off stdout.

## Notes
- No automated test can exercise this — it requires real Apple Container
  Framework binaries and OS-level networking behavior that CI doesn't have
  (per `docs/apple-container-setup.md`, real networking supp requires
  macOS 26 beta+ and known limitations on macOS 15).
- If only macOS 15 hardware is available, expect and document the "limited
  networking" caveat from `docs/apple-container-setup.md` rather than
  treating a network glitch as a regression.
