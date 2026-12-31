### Fixed

- A dataclass in a `ctx.log`, `ctx.log_error` or `ctx.debug` field no longer prints a
  credential-named field in clear on the stderr log line: in every format it writes its
  `repr` with each such field `[REDACTED]` at any depth
  (`Box(name='b', password='[REDACTED]')`), or `[REDACTED]` whole when its class writes
  its own `__repr__` or `__str__`, as on the warning and error lines (REQ-F-034) (#749)
