### Fixed

- A tuple subclass whose own `__iter__` raises, in an error's context, a log field, or an
  audit log entry, is written whole as `[REDACTED]`. Its error escaped redaction, so an
  `exec_fallback` raising `ParseError` with one in its context ended the run with no JSON
  envelope (#578)
