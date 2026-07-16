# Web UI: configuration editor save/reload/backup/restore (Configuration tab)

**Feature:** Gradio dashboard, Configuration tab (`web_ui/gradio_app.py::_create_config_tab`, `_save_config`, `_reload_config`, `_create_backup`, `_restore_backup`)
**Priority:** high
**Type:** functional

## Prerequisites
- `uv run meta-mcp start --config /path/to/writable-meta-server.yaml
  --log-level DEBUG` — must be started with an explicit `--config` pointing
  at a file you can inspect/diff (the save path is a no-op without
  `config_path` set, see `set_config_path`)
- Browser at `http://localhost:8080`
- A text editor / `diff` to compare the on-disk file before and after

## Test Steps
1. Go to the "Configuration" tab; confirm the YAML editor shows the current
   running config (matches the file passed via `--config`).
2. Edit a real, valid field (e.g. `strategy.max_tools` from 10 to 7) in the
   editor.
3. Click "Validate" — confirm it reports success for valid YAML/schema.
4. Introduce a deliberate error (e.g. an unknown top-level key, since every
   config model uses `extra="forbid"`) and click "Validate" — confirm it
   reports a clear Pydantic validation error, not a raw traceback.
5. Revert the error, keep the valid edit, and click "Save Configuration".
6. Outside the browser, open the actual config file on disk and confirm the
   edited value was persisted (`save_config` actually wrote it), not just
   updated in the in-memory `server_config`.
7. Click "Reload from File" and confirm the editor content matches what's on
   disk (round-trips correctly).
8. Click "Create Backup", then make another edit, "Save Configuration"
   again, then click "Restore Backup" — confirm the editor reverts to the
   pre-edit YAML (this is in-memory only per `_create_backup`/
   `_restore_backup` — confirm it does NOT touch the on-disk file until you
   explicitly Save again).
9. Click "Reset to Defaults" and confirm it shows the default `MetaMCPConfig`
   YAML without saving it anywhere.
10. Restart `meta-mcp start` with the saved config file from step 6 and
    confirm the edited value (e.g. `max_tools: 7`) actually takes effect at
    startup.

## Expected Result
- Save/Reload/Backup/Restore/Validate/Reset all complete without
  cross-event-loop errors and reflect real file-system state where
  documented (Save and Reload touch disk; Backup/Restore/Reset do not).
- A config edited and saved through the UI is honored on the next server
  restart.

## Notes
- This tab's handlers are synchronous (no `_run_on_main_loop` dispatch), but
  `_save_config`/`_reload_config` do real file I/O (`save_config`,
  `load_config`) that automated unit tests don't exercise against a live
  running server + real file on disk.
- Confirm the dashboard was actually started with `--config` pointing at a
  real path for this test — without it, `self.config_path` is `None` and
  Save silently updates only the in-memory config, which is worth
  confirming produces a clear status message rather than looking like a
  successful disk write.
