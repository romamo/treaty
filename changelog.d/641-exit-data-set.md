### Fixed

- A `set` or `frozenset` holding a secret in the `data` of a `treaty.Exit` raised by a
  stdin record's `__post_init__` is refused with `INVALID_EXIT`, as a set with nothing to
  hide is: redacting the record's secret values keeps it a set of its type, where it was
  turned into a list first, so whether the run was refused depended on what the set held.
  An `app.scalar` registered for the set still serializes it, its text redacted, and the
  data a handler gets when it catches the `Exit` is still redacted (#641)
