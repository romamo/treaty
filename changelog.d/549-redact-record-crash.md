### Fixed

- `stdin_records=`: a record whose `__post_init__` crashes (raises anything but a
  `ParseError`, `InvalidValue`, or `treaty.Exit`) no longer echoes the values of its
  secret-named fields in the `HANDLER_CRASHED` error of a streaming command or a `Batch[T]`
  command's read-ahead: where the exception's message quotes one, its spellings are
  `[REDACTED]`, as in `RECORD_INVALID`, and the rest of the message stays. The stderr
  traceback is unchanged. Values under 4 characters stay, as elsewhere (#549)
