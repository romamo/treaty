### Fixed

- A `ctx.warn` warning's `--format ndjson` line on stderr no longer writes in clear a value
  under a credential-named context key: `ctx.warn("CODE", "...", password="...")` writes it
  `[REDACTED]`, at top level or nested, as an error's context is on that line. The
  envelope's `warnings` on stdout are unchanged, since stdout is not redacted by name, as
  an error's context there is not (#723)
