### Fixed

- `stdin_records=`: the values of a failed record's secret-named fields no longer reach
  stderr where the handler catches the record's error and logs it with `ctx.log` (the
  crash's message, or the cause of a `treaty.Exit` its `__post_init__` raised), nor in the
  traceback of a mutating handler that crashes past its timeout: they are `[REDACTED]`
  wherever a secret argument's value is, from the moment the record fails, a redaction made
  earlier on another thread included. A handler's own `treaty.Exit` that quotes one is
  redacted on stdout too. So is a record whose `__post_init__` calls `sys.exit()` with
  one in its message, in `HANDLER_CRASHED` and its traceback (#557)
