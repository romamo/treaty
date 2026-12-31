### Fixed

- `stdin_records=`: a handler that catches the `treaty.Exit` a record's `__post_init__`
  raises and returns its `data` no longer writes the record's secret-named fields' values
  in the success envelope when that data holds a registered scalar's or an output
  adapter's value: such a value is serialized through its `serialize=` or `dump`, then
  redacted, as the error path redacts it once serialized. A value with nothing to hide is
  written as before, and one whose `serialize=` raises is answered as one holding no
  secret is (#711)
