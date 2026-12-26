### Security

- `stdin_records=`: a record that fails to build no longer echoes the values of its
  secret-named fields (`api_token`, `password`, a list or mapping under such a name): where
  its `__post_init__` raises a `ParseError` or `InvalidValue` quoting one, or a registered
  scalar's `parse=` rejects one, the value, its `str` and `repr`, and its escaped forms are
  `[REDACTED]` in the `RECORD_INVALID` error of a streaming command and the `ARG_ERROR` of a
  `Batch[T]` command's read-ahead, in its message, `context`, and `suggestion`, as they
  already were for arguments. A secret scalar's rejection reads `value for 'api_key' is not
  a valid ApiKey`, without the parser's own words. Values under 4 characters stay, as
  elsewhere, and other fields' values are shown as before (#544)
