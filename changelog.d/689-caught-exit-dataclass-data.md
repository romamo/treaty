### Fixed

- `stdin_records=`: a handler that catches the `treaty.Exit` a record's `__post_init__`
  raises and returns its `data` no longer writes the record's secret-named fields' values
  in the success envelope when that data holds a dataclass: a dataclass there, nested ones
  included, is rebuilt as one of its type with those values `[REDACTED]` in its fields, so
  it serializes as before with only its leaves changed. One whose field read raises is
  written as `[REDACTED]`. A container in that data that holds itself is now refused with
  `INVALID_EXIT` whatever it holds, where one holding a secret was written with `[CYCLE]`
  (#689)
