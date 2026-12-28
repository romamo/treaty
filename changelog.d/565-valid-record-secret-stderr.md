### Fixed

- `stdin_records=`: a handler that logs a valid record's secret-named field, such as
  `ctx.log(record.api_token)` under `-v`, no longer prints its value on stderr: it is
  `[REDACTED]` wherever a secret argument's value is, from the moment the record is built,
  as a failed record's already were, a record the handler logs after reading later ones
  included. A handler's own `treaty.Exit` that quotes one is redacted on stdout too. The
  redaction's work per line stays the same however many records' secrets the run has
  learned, so a handler logging a line per record over thousands of records stays linear
  (#565)
