### Fixed

- `stdin_records=`: a `treaty.Exit` that a record's `__post_init__` raises no longer echoes
  the values of the record's secret-named fields in its `detail`, `fix_command`, or `data`
  either: each string there (nested lists and mappings too, mapping keys included) has them
  `[REDACTED]`, as #547 made them in its message, `context`, and `suggestion`. A number or
  a dataclass in `data` is left as it is, so the output shape stays (#552)
