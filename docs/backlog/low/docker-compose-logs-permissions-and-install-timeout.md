# docker-compose logs-mount permissions note + install.sh macOS `timeout`

## Summary
Two small hygiene fixes: (1) document/handle the `./logs` bind-mount
permissions in `docker-compose.yml`, and (2) make `install.sh` not depend on
`timeout`, which is absent by default on macOS.

## Context / motivation
1. `docker-compose.yml` mounts `./logs:/app/logs`. Depending on host UID/GID and
   the container user, the container may be unable to write there, so file
   logging silently fails. A README note (and/or a compose tweak) should call
   this out.
2. `install.sh:100` runs `timeout 10 uv run meta-mcp health ...`. `timeout(1)`
   is a GNU coreutils binary present on Linux but **not** on stock macOS (it
   ships as `gtimeout` via `brew install coreutils`). On macOS the line fails
   with "command not found", breaking the post-install health probe.

## Acceptance criteria
- README (Docker section) notes the logs-mount permission requirement, or the
  compose file is adjusted so logging works out of the box.
- `install.sh` degrades gracefully when `timeout` is unavailable (detect it,
  fall back to `gtimeout`, or skip the timeout wrapper) so it runs cleanly on
  macOS.
