### Fixed

- A `treaty.Exit` whose `data` holds itself, such as a dict with `d["self"] = d`, ends
  the run as `INVALID_EXIT`, as the same cycle in its `context` does, instead of
  `HANDLER_CRASHED` with a `RecursionError` (#631)
