# Tool-name collision handling after sanitization

## Summary
`server/mcp_stdio.py::public_tool_name` can map two distinct child tools to the
same public MCP name, silently shadowing one of them in the reverse lookup.

## Context / motivation
`public_tool_name` replaces every character outside `[a-zA-Z0-9_-]` with `-`
and truncates the result to the MCP-mandated 64 characters. Two different
`{server_name, tool_name}` pairs can therefore collapse to an identical public
name (e.g. via different illegal chars sanitizing to `-`, or via truncation of
long names). The public-name -> internal-id map keeps only the last writer, so
one tool becomes unreachable with no warning.

## Acceptance criteria
- Collisions are detected when building the public tool list.
- Colliding names are disambiguated deterministically (e.g. a numeric suffix)
  and/or a warning is logged naming both tools.
- A unit test constructs two tools that collide after sanitization/truncation
  and asserts both remain individually callable.
