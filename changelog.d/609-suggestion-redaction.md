### Fixed

- A handler's `Exit.ARG_ERROR` or `ParseError` has the run's secret values `[REDACTED]`
  in the `VALIDATION_AFTER_START` envelope's `error.suggestion` and in the plain `hint:`
  line on stderr, as in its message and context. The suggestion was written as given, so
  `ParseError("bad", suggestion=f"try {args.token}")` put a secret flag's value on stdout
  or stderr (#609)
