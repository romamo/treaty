### Fixed

- A `str` subclass key nested in a `ctx.log` field's value is now judged by both of its
  texts, as an error context's key is: a key holding `"password"` whose `__str__` returns
  other text, or the reverse, has its value written `[REDACTED]` on the log line. Before,
  the value was made JSON first, which writes the key by its `__str__` alone, and only that
  text was judged (#707)
