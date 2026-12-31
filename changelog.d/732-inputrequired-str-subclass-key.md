### Fixed

- An `InputRequired` no longer writes in clear the value under a context key that is a
  `str` subclass holding a secret name its `__str__` hides: a key holding `"password"`
  whose `__str__` returns `"x"`, or raises, at top level or nested, has its value written
  `[REDACTED]` on the plain stderr lines and the `--format ndjson` error line, as a
  `ParseError`'s context is since #724. The keys are printed as before, and the JSON
  envelope on stdout and the exit code are unchanged (#732)
