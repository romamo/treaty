### Fixed

- An object whose `__str__` raises in an error's context, a log field, or an audit log
  entry, as a value or as a mapping key, is written as `[UNPRINTABLE]`, a second such key
  as `[UNPRINTABLE]#2`; never part of its text. An `exec_fallback` raising `ParseError`
  with such an object in its context made `App.run` raise the `__str__` error and write
  no envelope (#585)
