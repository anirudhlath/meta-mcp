# Document the _shutdown_complete single-use contract

## Summary
`MetaMCPServer._shutdown_complete` makes `shutdown()` idempotent but also makes
a server instance terminal (it cannot be re-initialized after shutdown). This
contract is implicit and should be documented.

## Context / motivation
`shutdown()` sets `_shutdown_complete = True` and early-returns on subsequent
calls, which is correct for idempotency. However, nothing resets the flag, so
calling `initialize()` again after `shutdown()` yields a half-alive server
whose next `shutdown()` is a silent no-op. Callers currently rely on the
convention "one MetaMCPServer instance per process lifetime" without it being
stated anywhere.

## Acceptance criteria
- The class and/or `shutdown()`/`initialize()` docstrings state that shutdown
  is idempotent **and terminal** — a shut-down instance must not be reused.
- Optionally, `initialize()` raises a clear error if called after shutdown.
