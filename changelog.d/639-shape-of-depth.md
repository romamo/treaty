### Fixed

- A `treaty.Exit` whose `data` nests deeper than the 400 arrays and objects any output
  may, such as 5000 lists, ends the run as `INVALID_EXIT`, as a cycle in it does,
  instead of `HANDLER_CRASHED` with a `RecursionError` (#639)
