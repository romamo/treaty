### Fixed

- A `set` or `frozenset` holding a secret in the context of a `treaty.Exit` raised by a
  stdin record's `__post_init__` is refused with `INVALID_EXIT`, as a set with nothing to
  hide is: the record's context is serialized before its secret values are redacted, as
  any `Exit`'s is. It was redacted into a list first, so whether the run was refused
  depended on what the set held. An `app.scalar` registered for the set still serializes
  it, its text redacted, and a value under a secret-named key, such as `api_token`, is
  still written `[REDACTED]` (#597)
