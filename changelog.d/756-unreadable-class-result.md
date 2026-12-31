### Fixed

- A handler, `def` or `async def`, that returns as its whole result a value whose
  `__class__` read raises is refused as `INVALID_OUTPUT` with its envelope, as such a
  value inside its data is, instead of ending the run in `HANDLER_CRASHED` with a
  traceback, or escaping `App.run` for an `async def` handler (#756)
