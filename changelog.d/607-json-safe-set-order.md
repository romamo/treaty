### Fixed

- Error context: a set, such as one in an `exec_fallback` refusal's context, is written as
  an array sorted by each item's text, after its secrets are redacted, instead of in hash
  order, which changed from run to run (#607)
