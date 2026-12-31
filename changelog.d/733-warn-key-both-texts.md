### Fixed

- A `ctx.warn` warning's `--format ndjson` line on stderr judges each context key by both
  of its texts, its own and its `str`, as an error's context is: a `str` subclass key
  holding `password` whose `__str__` returns other text no longer has its value written
  in clear there, at top level or nested. The key is still written by its `str`, and the
  envelope's `warnings` on stdout are unchanged (#733)
