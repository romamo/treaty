### Changed

- A replayed passthrough success (an idempotency key seen before, so no tool runs) in any
  format but `json` and `jsonl` writes one line on stderr after its warning lines,
  `note: IDEMPOTENT_REPLAY: the tool did not run; answered from the stored result`, where
  it wrote nothing, so a caller can tell nothing ran; it is no warning, so
  `--warnings-as-errors` keeps the replay exit 0. JSON mode, the `--output` file, stdout,
  and the exit code are unchanged (#530)
