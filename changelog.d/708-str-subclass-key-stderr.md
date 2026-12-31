### Fixed

- A context key that is a `str` subclass whose own `__str__` returns other text no longer
  has its value written in clear on an error's plain stderr lines or its `--format ndjson`
  error line: a key holding `"label"` whose `__str__` returns `"password"`, or one holding
  `"password"` whose `__str__` returns `"x"`, at top level or nested, has its value written
  `[REDACTED]`, as the JSON envelope's walk does since #694 (#708)
