### Fixed

- An object such as a dataclass in an `exec_fallback`'s `ParseError` or `InputRequired`
  context has the run's secret values `[REDACTED]` in the text it is written as. It was
  scrubbed as it was and stringified afterwards, so
  `ParseError(context={"box": Box(token)})` printed `Box(value='<token>')` in
  `error.context` and `errors[0].context` (#579)
