### Fixed

- A handler or an `exec_fallback` raising `InputRequired` with a message that isn't text,
  or a suggestion that isn't text or None, such as `suggestion=["pass --yes"]`, is refused
  with `INVALID_EXIT` (exit 1, phase `execution`), as a phase 1 `ParseError` is. A non-text
  message made `App.run` raise `TypeError` and write no envelope, and a non-text suggestion
  was written to `error.suggestion` and `error.fix_required` as given (#680)
