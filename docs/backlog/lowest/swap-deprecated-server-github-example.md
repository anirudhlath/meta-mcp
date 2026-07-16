# Swap the deprecated server-github example

## Summary
`examples/child-servers/README.md` references
`@modelcontextprotocol/server-github`, which is deprecated/archived.

## Context / motivation
The child-server examples (README.md lines ~46 and ~91) use
`npx -y @modelcontextprotocol/server-github`. That package has been deprecated
in favor of the official GitHub MCP server. Shipping a deprecated example
misleads new users and may stop working.

## Acceptance criteria
- Replace the example with a maintained GitHub MCP server, or clearly annotate
  the existing entry as deprecated with a pointer to the current one.
- Any other references to the deprecated package are updated consistently.
