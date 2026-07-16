# Docker Compose full-stack deployment

**Feature:** `docker-compose.yml` + `Dockerfile` (meta-mcp service + qdrant)
**Priority:** critical
**Type:** integration, regression

## Prerequisites
- Docker + Docker Compose installed and running
- This repo checked out fresh (clean working tree so the build reflects
  what's actually committed, not local edits)
- Ports 8080, 6333, 6334 free on the host

## Test Steps
1. From the repo root, run `docker compose up -d --build`.
2. Confirm the image builds successfully from the multi-stage `Dockerfile`
   (`uv sync --frozen --no-dev` in the builder stage completes without
   dependency resolution errors).
3. Run `docker compose ps` and confirm both `qdrant` and `meta-mcp` services
   reach `running`/`healthy` state — `meta-mcp` has `depends_on: qdrant:
   condition: service_healthy`, so it should not start until Qdrant's own
   healthcheck (`curl -f http://localhost:6333/collections`) passes.
4. Poll `docker inspect --format='{{.State.Health.Status}}' <meta-mcp
   container>` until it reports `healthy` (per the Dockerfile's
   `HEALTHCHECK ... CMD curl -f http://localhost:8080/`), and confirm it
   does so within the `start-period=60s` / `retries=3` window rather than
   flapping to `unhealthy`.
5. From the host, open `http://localhost:8080` and confirm the Gradio
   dashboard loads (this is `config/docker.yaml`'s web UI bound to
   `0.0.0.0:8080`).
6. Confirm `http://localhost:6333/collections` is reachable from the host
   and that the dashboard's vector-backed strategies (vector/rag) can
   actually reach Qdrant at the `qdrant` service hostname from inside the
   container (check container logs for successful Qdrant initialization,
   not a "connection refused" warning).
7. Check that `./config`, `./logs`, and `./docs` bind mounts on the host
   reflect what the container writes (e.g. `./logs/meta-server.log` appears
   on the host after some activity).
8. Run `docker compose down` and `docker compose up -d` again (no
   `--build`) to confirm the `qdrant_storage` named volume persists data
   across a stack restart.
9. Run `docker compose logs meta-mcp` and confirm no stack traces or
   repeated crash-restart loops in steady state.

## Expected Result
- Full stack comes up clean from a fresh `docker compose up`, both
  containers reach a healthy state, and the dashboard + Qdrant are both
  reachable from the host on the documented ports.
- Container-to-container networking (`meta-mcp` → `qdrant` by service name)
  works without needing `localhost` or manual IP configuration.

## Notes
- This is explicitly listed in the release scope ("Docker/compose
  restoration") but has no automated coverage — the test suite runs with no
  Docker/Qdrant by design (resilient init). This is the only way to catch a
  regression in the Dockerfile, compose file, or `config/docker.yaml`
  together.
- Worth also checking `docker compose up -d` (first run, no prior `pull`) to
  make sure the `qdrant/qdrant:latest` image pulls cleanly, since
  `install.sh` separately does `docker-compose pull qdrant` before `up`.
