### Fixed

- A dataclass in a `ctx.warn` context or an error's context no longer prints a
  credential-named field in clear on stderr: the `--format ndjson` warning and error lines
  and the error's lines at a terminal write its `repr` with each such field `[REDACTED]`
  at any depth (`Box(name='b', password='[REDACTED]')`), or `[REDACTED]` whole when its
  class writes its own `__repr__` or `__str__`, as a credential-named key is masked there
  (REQ-F-034). The envelope on stdout keeps its text (#745)
