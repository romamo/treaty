### Fixed

- A namedtuple field named like a secret, such as `token` in
  `Pair = namedtuple("Pair", ["token", "n"])`, is now written `[REDACTED]` wherever a
  mapping key of that name is: in a `ctx.log` field, on a `treaty.Exit` context's stderr
  lines (the `--format ndjson` error line and the prose lines), on the `--format ndjson`
  warning line, and in the audit log entry of an argument holding one. The value was made
  JSON first, a plain list whose field names were gone, before the name-based masking
  read it. The namedtuple is still written as a JSON array with only that item masked,
  and stdout, which is not redacted by name, is unchanged (#600)
