### Fixed

- A stdin record's `__post_init__` raising a `treaty.Exit` whose `data` is nested more
  than 400 arrays and objects deep is refused with `INVALID_EXIT`, the refusal any Exit
  with data that deep gets, and a handler that catches that Exit and returns its data
  gets the `INVALID_OUTPUT` depth refusal. Data nested 5,000 levels deep ended the run in
  `HANDLER_CRASHED` from a `RecursionError`: redacting the record's secrets out of a
  command's data now walks one frame per level and stops at that depth (#691)
