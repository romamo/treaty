### Fixed

- A command's data holding a value whose `__class__` read raises, as a value or as a
  mapping key, is refused as `INVALID_OUTPUT` with its envelope, as NaN is, instead of
  ending the run in `HANDLER_CRASHED` with a traceback (#750)
