### Fixed

- A `ParseError` whose context holds an object whose `__getattribute__` raises no longer
  makes `App.run` raise that error with no envelope: raised by a handler, it is
  `INVALID_EXIT`, since nothing proves the object holds no `treaty.External`; raised
  before the handler, the object is written as `[UNPRINTABLE]` (#642)
