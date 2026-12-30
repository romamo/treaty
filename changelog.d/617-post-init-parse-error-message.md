### Fixed

- An args `__post_init__`, a scalar's `parse=`, or an `exec_fallback` raising `ParseError`
  with a message that isn't text, such as `ParseError(123)`, is refused with `INVALID_EXIT`
  (exit 1, phase `validation`). It made `App.run` raise `TypeError` and write no
  envelope (#617)
