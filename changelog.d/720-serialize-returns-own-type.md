### Fixed

- A registered scalar whose `serialize=` returns a value of its own type again, or an
  output adapter whose `dump` returns a value of its base, no longer recurses until
  `RecursionError` and ends as `HANDLER_CRASHED` with a traceback: the value is refused as
  `INVALID_OUTPUT` in data, or `INVALID_EXIT` in an exit's context, naming the scalar or
  adapter. A caught record `Exit`'s data holding such a value is refused the same way
  (#720)
