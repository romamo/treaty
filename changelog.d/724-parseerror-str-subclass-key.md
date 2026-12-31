### Fixed

- A `ParseError` a handler, an args `__post_init__` or a scalar's `parse=` raises, or the
  `Exit.ARG_ERROR` treaty turns into one, no longer writes in clear the value under a
  context key that is a `str` subclass holding a secret name its `__str__` hides: a key
  holding `"password"` whose `__str__` returns `"x"`, or raises, at top level or nested, has
  its value written `[REDACTED]` on the plain stderr lines and the `--format ndjson` error
  line, as an `Exit`'s context is since #708. The keys are printed as before, and the JSON
  envelope on stdout is unchanged (#724)
