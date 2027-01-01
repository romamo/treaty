### Fixed

- A `ParseError` an args `__post_init__` or a scalar's `parse=` raises no longer writes in
  clear, in the `errors[].context` of the `--format ndjson` error line, the value under a
  key that is a `str` subclass holding a secret name its `__str__` hides: each collected
  item's context keys are judged by both texts, as the error's own context is since #724.
  The keys are printed as before, and the JSON envelope on stdout is unchanged (#742)
