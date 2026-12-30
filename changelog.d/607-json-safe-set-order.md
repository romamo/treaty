### Fixed

- Error context: a set with no secret in it, such as one in an `exec_fallback` refusal's
  context, is written as an array sorted by each item's text, as a set that held a secret
  already was, instead of in hash order, which changed from run to run (#607)
