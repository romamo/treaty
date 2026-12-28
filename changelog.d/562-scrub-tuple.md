### Fixed

- A tuple in an error's context, a log field, or an audit log entry has its secret values
  `[REDACTED]` as a list's are, and stays a tuple; it was written as it was, so a
  `stdin_records=` record whose `__post_init__` raises a `treaty.Exit` with
  `context={"pair": (self.api_token, 1)}` printed the token on stdout and stderr (#562)
