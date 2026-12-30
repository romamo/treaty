### Fixed

- `stdin_records=`: a dataclass in the `data` of a `treaty.Exit` that a record's
  `__post_init__` raises no longer writes the values of the record's secret-named fields:
  `data` is redacted once serialized, so each string in it, a dataclass's fields included,
  has them `[REDACTED]`, and its keys and field order stay (#560)
