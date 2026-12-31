### Fixed

- An `Exit`'s data holding a value whose `__class__` read raises, as a value or as a
  mapping key, is refused as `INVALID_EXIT` with its envelope, as NaN in it is, instead
  of ending the run in `HANDLER_CRASHED` with a traceback (#755)
