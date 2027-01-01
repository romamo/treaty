### Fixed

- A top-level error context value that is a `str` subclass whose own `__format__` or
  `__str__` raises no longer crashes the run on an error's plain stderr lines: it is
  printed `[UNPRINTABLE]`, as an object whose `__str__` raises is since #585. A `str`
  subclass that raises nothing, such as a `StrEnum` member, prints the same text as
  before (#657)
