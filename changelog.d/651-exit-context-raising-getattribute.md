### Fixed

- A declared `treaty.Exit` whose context holds an object whose `__getattribute__` raises
  no longer ends in `HANDLER_CRASHED`: the run ends in the Exit's own envelope and code,
  with that value written as `[UNPRINTABLE]`, as one whose `__str__` raises is (#651)
