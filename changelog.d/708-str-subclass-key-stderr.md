### Fixed

- A context key that is a `str` subclass whose own `__str__` returns other text no longer
  has its value written in clear on an error's plain stderr lines or its `--format ndjson`
  error line: a key holding `"label"` whose `__str__` returns `"password"`, or one holding
  `"password"` whose `__str__` returns `"x"`, at top level or nested, has its value written
  `[REDACTED]`, as the JSON envelope's walk does since #694 (#708)
- A top-level context key that is a `str` subclass whose `__str__` raises no longer
  crashes the run on an error's plain stderr lines: it is printed `[UNPRINTABLE]`, as the
  `--format ndjson` error line writes it (#708)
