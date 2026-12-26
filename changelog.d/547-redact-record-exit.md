### Fixed

- `stdin_records=`: a `treaty.Exit` that a record's `__post_init__` raises no longer echoes
  the values of the record's secret-named fields: they are `[REDACTED]` in its message,
  `context` (nested lists and mappings too), and `suggestion`, as #544 made them in a
  `RECORD_INVALID` error, in a streaming command and a `Batch[T]` command's read-ahead alike.
  The error's code and exit status stay the author's (#547)
