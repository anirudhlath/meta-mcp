# Web UI: child-server restart button (System Monitor tab)

**Feature:** Gradio dashboard, System Monitor tab (`web_ui/gradio_app.py::_create_monitor_tab`, `_restart_child_server`)
**Priority:** high
**Type:** functional

## Prerequisites
- `uv run meta-mcp start --log-level DEBUG` running with at least one real
  child server configured
- Browser at `http://localhost:8080`
- Ability to observe the child server's OS process (e.g. `ps aux | grep
  <child-server-command>`) to confirm restart actually happens at the
  process level, not just in the UI

## Test Steps
1. Go to the "System Monitor" tab and note the current PID and uptime shown
   for a running child server in the "Child Servers" dataframe.
2. In a terminal, confirm that PID is a real running process.
3. Select that server from the "Select Server to Restart" dropdown and click
   "Restart Server".
4. Confirm the button click completes (no cross-loop `RuntimeError`, no
   indefinite spinner) and the dataframe refreshes.
5. Confirm the displayed PID changed and the old PID is no longer a live
   process (it was actually killed and a new one spawned), per
   `ChildServerManager.restart_server` → `_stop_server` + respawn.
6. Confirm tools from that server are still callable afterward from the
   Tool Testing tab (i.e. the manager re-established its client connection
   after restart).
7. Click "Refresh Status" and confirm server status, metrics, child-server
   table, and health results all update together.
8. Let the 30-second auto-refresh timer fire at least once (wait ~35s) and
   confirm it updates the same panels without user interaction.
9. Click "Run Health Check" in this tab and confirm it returns real health
   JSON (via `HealthChecker.run_health_check`), not a stale/mocked payload.

## Expected Result
- Clicking "Restart Server" actually restarts the OS-level child process,
  not just refreshes stale UI state.
- The child server is usable again immediately after restart (tools still
  work from the Tool Testing tab).
- Auto-refresh and manual refresh both work without throwing loop errors.

## Notes
- Automated tests mock `child_manager.restart_server` and `app.launch`
  entirely, so they verify the handler *calls* the right coroutine on the
  right loop but never verify the underlying process is actually killed and
  respawned, or that the UI reflects real subprocess state.
- Worth trying this against a child server that fails to restart cleanly
  (e.g. kill -9 it out-of-band first) to see whether the UI surfaces a
  clear error rather than hanging.
