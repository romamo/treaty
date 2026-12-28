### Fixed

- A list, dict, or tuple that holds itself in an error's context, a log field, or an
  audit log entry is redacted with the cycle cut: where the container comes back inside
  itself it is written as `[CYCLE]`. An `exec_fallback` raising
  `ParseError(context={"loop": loop})` with `loop.append(loop)` made `App.run` raise
  `RecursionError` and write no envelope (#580)
