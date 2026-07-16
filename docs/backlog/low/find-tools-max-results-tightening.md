# find_tools max_results bool/negative tightening

## Summary
The `find_tools` meta-tool accepts `max_results` values that are booleans,
negative, or zero without validation.

## Context / motivation
`server/mcp_stdio.py`'s `find_tools` handler slices the selection by
`max_results`. Because `bool` is a subclass of `int` (`True == 1`, `False ==
0`) and there is no lower-bound check, a client can pass `true`, `0`, or a
negative number and get surprising behavior (empty list, or a `[:False]`
slice). The input schema advertises `integer` but does not constrain the range.

## Acceptance criteria
- `max_results` is validated/coerced to a positive integer with a sane default
  and an upper bound.
- Non-int (including `bool`), zero, and negative values are rejected or clamped
  consistently.
- Unit tests cover `bool`, `0`, and negative inputs.
