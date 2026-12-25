### Changed

- A passthrough command that succeeds under `--format plain` (or `<APP>_FORMAT=plain`) writes
  nothing of treaty's on stderr, where it wrote its JSON envelope line whatever `--format`
  said; a warning the run carries, such as `OUTPUT_UNWRITABLE`, is a
  `warning: <CODE>: <message>` line instead. JSON mode, the default off a terminal, keeps the
  envelope on the last line of stderr, the `--output` file gets the envelope in every mode,
  and the tool's own stdout and stderr and the exit code are unchanged (REQ-C-031, D-18)
  (#519)
