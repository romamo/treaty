### Fixed

- A declared `treaty.Exit` whose context holds a member of an `Enum` whose own `value`
  property raises no longer ends in `HANDLER_CRASHED`: the run ends in the Exit's own
  envelope and code, with that member written as `[UNPRINTABLE]`; in a command's data it
  is refused as `INVALID_OUTPUT` (#797)
