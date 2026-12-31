### Fixed

- `stdin_records=`: a handler that catches the `treaty.Exit` a record's `__post_init__`
  raises and returns its `data` no longer writes the record's secret-named fields' values
  in the success envelope when that data holds a `pathlib.Path`: a path is redacted by the
  text it is written as, as a string is, a relative one still joined to the working
  directory. A path with nothing to hide is written as before. The log layers' walk reads
  a path by its text too (#725)
