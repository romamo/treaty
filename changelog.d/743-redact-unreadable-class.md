### Fixed

- `stdin_records=`: when the `data` or `context` of the `treaty.Exit` a record's
  `__post_init__` raises holds a value or mapping key whose `__class__` read raises, the
  redaction of the record's secret-named fields' values no longer raises that value's
  error: the value is left as it is, so the run answers it as it does the same value with
  no secret to redact, and a handler that catches the Exit gets it with its other values
  redacted (#743)
