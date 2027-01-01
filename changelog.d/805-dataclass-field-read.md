### Fixed

- A declared `treaty.Exit` whose context holds a dataclass whose field read raises, a
  property or its `__getattribute__`, no longer ends in `HANDLER_CRASHED`: the run ends in
  the Exit's own envelope and code, with that dataclass written as `[UNPRINTABLE]`, as one
  whose `__class__` read raises is; in a command's data it is refused as `INVALID_OUTPUT`,
  naming the field (#805)
