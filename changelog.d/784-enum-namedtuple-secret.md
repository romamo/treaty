### Fixed

- A namedtuple held in a plain `Enum` member's value, such as `A = Pair("hunter2", 1)`
  with `Pair = namedtuple("Pair", ["token", "n"])`, now has its field named like a secret
  written `[REDACTED]` on the same log layers as a namedtuple held directly: a `ctx.log`
  field, the `--format ndjson` warning line, a `treaty.Exit` context's stderr lines, and
  the audit log entry. The member is still written as its value, a JSON array with only
  that item masked; an `IntEnum` or `StrEnum` member, a member with no such field, and
  stdout are unchanged. A member whose own `value` property raises is now written
  `[UNPRINTABLE]` in a `ctx.log` field and in a warning's context instead of crashing the
  command (#784)
