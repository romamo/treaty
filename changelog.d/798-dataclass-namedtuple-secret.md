### Fixed

- A namedtuple held in a dataclass field, such as `Box(Pair("hunter2", 1))` with
  `Pair = namedtuple("Pair", ["token", "n"])`, now has its field named like a secret
  written `[REDACTED]` on the same log layers as a namedtuple held directly: a `ctx.log`
  field, the `--format ndjson` warning line, a `treaty.Exit` context's stderr lines, and
  the audit log entry. The dataclass is still written as before, as its text in a log
  field or a warning's context and as an object of its fields in an error's context,
  with only that item masked; a dataclass with no such field and stdout are unchanged.
  A dataclass whose nesting runs past the depth limit or node budget of those stderr
  lines is now written cut there, `...`, rather than as its whole text, and so is what
  follows a dataclass in the same value once those lines' node budget runs out (#798)
