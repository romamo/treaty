### Fixed

- A namedtuple field named like a secret, such as `token` in
  `Pair = namedtuple("Pair", ["token", "n"])`, is now written `[REDACTED]` on the stderr
  error lines (the `--format ndjson` error line and the prose lines) of a `ParseError`
  raised in an args `__post_init__`, a handler's `ParseError` or `Exit.ARG_ERROR`
  (`VALIDATION_AFTER_START`), and an `INPUT_REQUIRED` refusal. A namedtuple inside a
  dataclass is now masked too in a `treaty.Exit` context's stderr lines and in the audit
  log entry of an argument holding one. These paths made the context JSON, a plain list
  whose field names were gone, before the name-based masking read it. stdout, which is
  not redacted by name, is unchanged, and so is a context with no field named like a
  secret (#764)
