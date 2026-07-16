# Web UI: HTTP basic auth enforcement and fail-closed behavior

**Feature:** Gradio dashboard auth (`web_ui/gradio_app.py::start`, `config.web_ui.auth_enabled/username/password`)
**Priority:** high
**Type:** functional, regression

## Prerequisites
- A writable `meta-server.yaml` you can edit between runs
- A browser (including a private/incognito window, to get a clean auth
  prompt each time) and `curl`

## Test Steps
1. **Auth disabled (default):** set `web_ui.auth_enabled: false`, run
   `uv run meta-mcp start --config meta-server.yaml`, load
   `http://localhost:8080` — confirm it loads with no credential prompt.
2. **Auth enabled with credentials:** set
   ```yaml
   web_ui:
     enabled: true
     auth_enabled: true
     username: "admin"
     password: "correct-horse-battery-staple"
   ```
   restart the server, load `http://localhost:8080` in a fresh
   incognito window — confirm the browser shows an HTTP basic-auth login
   prompt before rendering the dashboard.
3. Enter wrong credentials — confirm access is denied (401 / prompt
   re-appears).
4. Enter the correct credentials — confirm the dashboard loads normally and
   all tabs function.
5. Confirm `curl -i http://localhost:8080/` (no credentials) returns
   `401 Unauthorized`, and `curl -i -u admin:correct-horse-battery-staple
   http://localhost:8080/` returns `200`.
6. **Fail closed on misconfiguration:** set `auth_enabled: true` but leave
   `username`/`password` unset (or blank), restart the server. Confirm per
   `gradio_app.py::start`, the server refuses to start the dashboard
   (`RuntimeError: Web UI auth enabled but credentials missing`) rather than
   silently launching it without a login prompt — check both the process
   exit/error behavior and (if the process stays up for other reasons, e.g.
   `serve` doesn't use the web UI at all) that port 8080 is simply not
   serving anything unauthenticated.
7. Repeat step 6 with only `username` set and `password` missing, and vice
   versa, to confirm both partial-credential cases also fail closed.

## Expected Result
- No credential prompt when auth is disabled.
- Real HTTP basic-auth challenge in an actual browser when enabled with both
  credentials set; wrong credentials rejected, correct credentials accepted.
- Enabling auth with missing/partial credentials never results in an
  unauthenticated dashboard being reachable — the server errors out instead
  of silently downgrading to no-auth.

## Notes
- Automated tests (`tests/test_web_ui.py::TestAuthentication`) verify that
  `app.launch` is called with the right `auth` kwarg and that the
  fail-closed path raises, but `app.launch` itself is mocked — they never
  drive a real Gradio server or a real browser's basic-auth dialog, so this
  is the only way to confirm the auth actually gates access end to end.
