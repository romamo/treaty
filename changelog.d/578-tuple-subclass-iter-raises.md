### Fixed

- A tuple subclass whose own `__iter__` raises, in an `exec_fallback` refusal's context, is
  written whole as `[REDACTED]`. Its error escaped redaction, so an `exec_fallback` raising
  `ParseError` with one in its context ended the run with no JSON envelope (#578)
