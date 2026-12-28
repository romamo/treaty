### Fixed

- A `set` or `frozenset` in an error's context, a log field, or an audit log entry has its
  secret values `[REDACTED]` as a list's are, and is written as a list of the redacted
  items sorted by their text. It was written as it was, so a secret in it reached stdout
  or stderr. A set with nothing to hide still goes through its `app.scalar` serializer
  (#573)
