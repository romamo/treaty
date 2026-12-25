### Changed

- A passthrough command that succeeds in any format but `json` and `jsonl` (`plain`, `tsv`,
  `ndjson`, `id`, a custom one, or the terminal default) writes nothing of treaty's on
  stderr, where it wrote its JSON envelope line whatever `--format` said; a warning the run
  carries, such as `OUTPUT_UNWRITABLE`, is a `warning: <CODE>: <message>` line instead. JSON
  mode, the default off a terminal, keeps the envelope on the last line of stderr, so a
  caller that reads it passes `--format json` or `--output PATH`, whose file gets the
  envelope in every mode; `--validate-only`, the tool's own stdout and stderr, and the exit
  code are unchanged (REQ-C-031, D-18) (#519)
