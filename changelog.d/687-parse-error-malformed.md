### Fixed

- A phase 1 `ParseError` from user code, such as an args `__post_init__` or a scalar's
  `parse=`, is refused with the exit 1 `INVALID_EXIT` envelope when its `errors` hold an
  entry that is not a `ParseError`, when its `code` or an item's is not text, or when an
  item carries `errors` of its own. The first crashed treaty with a traceback, the second
  wrote `error.code` as a JSON number, and the third dropped the item's own errors without
  a word (#687)
