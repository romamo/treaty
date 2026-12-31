### Fixed

- A namedtuple field named like a secret, such as `token` in
  `Pair = namedtuple("Pair", ["token", "n"])`, is now written `[REDACTED]` in a `ctx.log`
  field, on a `treaty.Exit` context's stderr lines (the `--format ndjson` error line and
  the prose lines), on the `--format ndjson` warning line, and in the audit log entry of
  an argument holding one. This covers a namedtuple held directly, or inside a mapping,
  list, tuple or set; one inside a dataclass or an enum member's value is not yet masked.
  The value was made JSON first, a plain list whose field names were gone, before the
  name-based masking read it. The namedtuple is still written as a JSON array with only
  that item masked, a registered scalar is still written by its own `serialize=`, and
  stdout, which is not redacted by name, is unchanged (#600)
