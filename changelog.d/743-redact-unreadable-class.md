### Fixed

- `stdin_records=`: when the `data` or `context` of the `treaty.Exit` a record's
  `__post_init__` raises holds a value or mapping key whose `__class__` read raises, the
  redaction of the record's secret-named fields' values no longer raises that value's
  error: the value is told by its type, so a `str` or number subclass among them is still
  redacted, and one of a type redaction never changes is left as it is, for the run to
  answer as it does the same value with no secret to redact. A handler that catches the
  Exit gets it with its other values redacted (#743)
