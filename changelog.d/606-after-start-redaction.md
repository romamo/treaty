### Fixed

- A `ParseError` raised by a handler, a stream, or a resource's `acquire` has the run's
  secret values `[REDACTED]` in the `VALIDATION_AFTER_START` envelope's `error.message`
  and `error.context`, at any depth, as a handler's `Exit.ARG_ERROR` has. They were
  written as given, so `ParseError("bad", context={"token": args.token})` put a secret
  flag's value on stdout (#606)
