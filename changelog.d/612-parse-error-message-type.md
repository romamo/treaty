### Fixed

- A handler or a resource's `acquire` raising `ParseError` or `Exit.ARG_ERROR` with a
  message that isn't text, such as `ParseError(123)`, is refused with `INVALID_EXIT`
  (exit 1, phase `execution`), as a `CliExit` with such a message already is. It made
  `App.run` raise `TypeError` and write no envelope (#612)
