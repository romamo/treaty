### Fixed

- A `ParseError` whose context holds an object whose `__getattribute__` raises no longer
  makes `App.run` raise that error with no envelope: it is `INVALID_EXIT`, since nothing
  proves the object holds no `treaty.External`, with `phase: validation` when raised
  before the handler; the JSON writer writes such an object as `[UNPRINTABLE]` (#642)
