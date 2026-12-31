### Fixed

- The `--format ndjson` error line on stderr no longer writes in clear a value under a
  credential-named key in an `errors` item's context: a `ParseError` from an args
  `__post_init__` or a scalar's `parse=` with `context={"password": "..."}` now writes it
  `[REDACTED]` under `errors[].context`, at top level or nested, as it already did under
  the error's own `context`. The envelope on stdout is unchanged, since stdout is not
  redacted by name (#737)
