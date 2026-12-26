### Fixed

- `--schema` or `--output-schema` over a bad `<APP>_AUDIT_LOG`, given to `mcp serve` or a
  passthrough command, writes its error envelope on the last line of stderr in JSON mode,
  where it wrote it on stdout, which the protocol or the tool owns (D-18). The schema's
  success, other commands, and the exit code are unchanged (#538)
