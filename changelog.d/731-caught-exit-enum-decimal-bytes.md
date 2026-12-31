### Fixed

- `stdin_records=`: a handler that catches the `treaty.Exit` a record's `__post_init__`
  raises and returns its `data` no longer writes the record's secret-named fields' values
  in the success envelope when that data holds an `Enum` member, a `Decimal`, `bytes` or a
  `treaty.Binary`: a member is redacted by the value it is written as, a `Decimal` by its
  decimal text, as an int is, and bytes, written base64-encoded, by the text they hold,
  `[REDACTED]` whole when they hold a secret. A value with nothing to hide is written as
  before (#731)
