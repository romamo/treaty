### Fixed

- `COMPLIANCE.md`'s REQ-C-031 row and the passthrough section of `docs/reference.md` now
  name the `note: IDEMPOTENT_REPLAY` line a replayed passthrough success writes on stderr
  in a text format, after its warning lines, for a session's idempotency key and an
  explicit `--idempotency-key` alike (#535)
