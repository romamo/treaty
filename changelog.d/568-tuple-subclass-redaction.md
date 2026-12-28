### Fixed

- A tuple subclass in an error's context, a log field, or an audit log entry has its
  secret values `[REDACTED]` as a plain tuple's are: a namedtuple stays one, and any other
  subclass holding a secret is written as a list. It was written as it was, so an
  `exec_fallback` raising `ParseError(context={"pair": Pair(token, 1)})` printed the
  token. A subclass with nothing to hide still goes through its `app.scalar` serializer
  (#568)
