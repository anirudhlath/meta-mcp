# Web UI: tool-selection testing and tool execution (Tool Testing tab)

**Feature:** Gradio dashboard, Tool Testing tab (`web_ui/gradio_app.py::_create_tool_testing_tab`)
**Priority:** high
**Type:** functional

## Prerequisites
- `uv run meta-mcp start --log-level DEBUG` running against a config with at
  least one real child server configured (e.g. `mcp-server-fetch`) so
  `list_tools()`/`find_tools` return non-empty results
- A browser pointed at `http://localhost:8080`
- This exercises the fix in `a120b9a fix(web-ui): dispatch handlers on main
  loop, wire auth, drop dead code` — before that commit, clicking any button
  here threw `RuntimeError: ... attached to a different loop` because Gradio
  handlers run on worker threads while the server's async resources are
  bound to the main loop

## Test Steps
1. Open the dashboard and go to the "Tool Testing" tab.
2. Enter a query (e.g. "search for files and directories") or click one of
   the quick-example buttons ("File Operations" / "Development" /
   "Analysis") to populate the query field.
3. Leave Strategy = "auto", click "Test Tool Selection".
4. Confirm results populate: the Selection Results JSON, confidence score,
   execution time, and tools-found count all render without an error toast
   or a stuck spinner.
5. Switch the Strategy dropdown to "vector" (and, if configured, "llm" /
   "rag") and re-run the test; confirm each specific-strategy path also
   returns results via `router.select_tools_with_metrics`.
6. Go to the "Available Tools" sub-tab and click "Refresh Tools"; confirm
   the dataframe populates with real tools from the running child servers.
7. Back in the results, pick a tool from the "Select Tool to Execute"
   dropdown, enter valid JSON arguments matching that tool's schema, and
   click "Execute Tool".
8. Confirm the Execution Result JSON shows a real result from the child
   server (not an error), the Execution History accordion records the call,
   and the "Validate JSON" button correctly flags deliberately malformed
   JSON (e.g. a trailing comma) before execution.
9. Click "Clear" and confirm all fields reset.

## Expected Result
- Every button click completes without a cross-event-loop `RuntimeError`
  and without needing to refresh the page.
- Tool selection and tool execution results reflect real child-server state,
  not stale/empty data.
- Execution history persists across multiple executions within the same
  browser session (Gradio `State`).

## Notes
- This is the core regression target of the cross-loop dispatch fix;
  automated tests only cover the dispatch helper (`_run_on_main_loop`) in
  isolation with a mocked server instance, not a live Gradio event loop
  under a real browser click.
- Try at least one tool call that intentionally fails (bad arguments or a
  tool that doesn't exist) to confirm the error path renders a readable
  error card instead of a raw traceback or hung request.
