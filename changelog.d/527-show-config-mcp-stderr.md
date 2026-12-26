### Fixed

- `--show-config` over a bad config layer or an invalid `TOOL_TRACE_ID`, given to
  `mcp serve` or a passthrough command, writes its error envelope on the last line of
  stderr in JSON mode, where it wrote it on stdout, which the protocol or the tool owns
  (D-18). `--show-config`'s success, other commands, and the exit code are unchanged (#527)
