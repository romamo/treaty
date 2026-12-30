### Fixed

- A list, tuple, set, or dict subclass whose own `__iter__` or `items()` raises, in a
  `treaty.Exit` context, a `ctx.warn` field, or another value being redacted, is written
  whole as `[REDACTED]`. Its error ended the run as `HANDLER_CRASHED` instead of the
  declared code, or crashed the redaction (#596)
