### Security

- `stdin_records=`: a handler that catches the `treaty.Exit` a record's `__post_init__`
  raises and returns its `context` no longer writes the record's secret-named fields'
  values in the success envelope: the context is redacted with them where the record is
  built, as its data already was, in its strings, numbers, namedtuples and dataclasses.
  A set in it is still refused with `INVALID_EXIT` whatever it holds, and a value whose
  type can't be read is still written `[UNPRINTABLE]`. A dataclass there whose field
  read raises is written `[REDACTED]`, where it crashed the run with `HANDLER_CRASHED` (#684)
