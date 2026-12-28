### Fixed

- An args `__post_init__`, a scalar's `parse=`, or an `exec_fallback` raising `ParseError`
  with a suggestion that isn't text, such as `suggestion=123`, is refused with
  `INVALID_EXIT` (exit 1, phase `validation`). From `__post_init__` or `parse=` it made
  `App.run` raise `TypeError` and write no envelope, and from `exec_fallback` it wrote an
  envelope whose `suggestion` wasn't text (#620)
