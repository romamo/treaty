### Fixed

- `stdin_records=`: a `treaty.Exit` that a record's `__post_init__` raises no longer echoes
  the values of the record's secret-named fields in its `detail`, `fix_command`,
  `fix_required`, `conflict_id`, or `data` either: each string there (nested lists, tuples,
  namedtuples and mappings too, mapping keys included) has them `[REDACTED]`, as #547 made
  them in its message, `context`, and `suggestion`. A number in `data` that spells a
  numeric secret is `[REDACTED]` too, as in a `context`; any other number, and a
  dataclass, is left as it is (#552)
