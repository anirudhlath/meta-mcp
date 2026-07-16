#!/bin/bash
# Convenience wrapper around `mcpdeck start`.
#
# `mcpdeck start` already detects the container runtime (Apple Container
# Framework on Apple Silicon macOS, Docker elsewhere) and brings up Qdrant
# itself -- see src/mcpdeck/health/setup_manager.py. This script just runs
# it from the project root so it can be invoked as ./scripts/start-mcpdeck.sh
# from any working directory.
#
# All arguments are forwarded as-is to `mcpdeck start`; run
# `uv run mcpdeck start --help` for the full flag list (--config,
# --mcp-servers-json, --web-ui/--no-web-ui, --host, --port, --log-level,
# --setup/--no-setup).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_ROOT"
exec uv run mcpdeck start "$@"
