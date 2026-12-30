### Fixed

- A `set` or `frozenset` holding a secret in the `data` of a `treaty.Exit` raised by a
  stdin record's `__post_init__` is refused with `INVALID_EXIT`, as a set with nothing to
  hide is: the record's `data` is serialized before its secret values are redacted, as its
  context is since #597. It was redacted into a list first, so whether the run was refused
  depended on what the set held. An `app.scalar` registered for the set still serializes
  it, its text redacted, and a secret in a valid `data` is still written `[REDACTED]`
  (#641)
