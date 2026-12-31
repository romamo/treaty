### Fixed

- A dataclass in an `errors` item's context no longer prints a credential-named field in
  clear on the `--format ndjson` error line: a `ParseError` from an args `__post_init__`
  or a scalar's `parse=` whose item context holds `Box("b", "hunter2")` now writes
  `Box(name='b', password='[REDACTED]')` under `errors[].context`, at any depth, as it
  already did under the error's own `context`. The envelope on stdout keeps its text
  (#752)
