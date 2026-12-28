### Fixed

- A list, dict, or tuple nested deeper than the envelope's depth limit (32 levels) in an
  error's context, a log field, or an audit log entry is redacted with the rest cut:
  past the limit it is written as `...`, as the envelope already writes it. An
  `exec_fallback` raising `ParseError` whose context held a list nested 5,000 levels made
  `App.run` raise `RecursionError` and write no envelope (#584)
