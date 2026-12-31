### Fixed

- A value whose class's metaclass raises on attribute lookup no longer ends the run in
  `HANDLER_CRASHED`: in a caught record Exit's data it is written as `[REDACTED]`, in an
  error's context as `[UNPRINTABLE]`, as one whose `__getattribute__` raises is, and in a
  command's data it is refused as a value that can't be serialized (#709)
