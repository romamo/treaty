### Fixed

- A namedtuple field named like a secret, such as `token`, has its value `[REDACTED]` in
  an error's context, a log field, or an audit log entry, as a mapping key named like one
  does. It was written as it was, so an `exec_fallback` raising
  `ParseError(context={"p": Pair("hunter2", 1)})` printed `hunter2`. A plain tuple and
  any other tuple subclass keep their items unnamed (#574)
