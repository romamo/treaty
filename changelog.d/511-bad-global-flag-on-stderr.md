### Fixed

- A bad global flag on `mcp serve` or a passthrough command, such as `--format yaml`,
  `--max-output x`, `--cwd` naming no directory, an unserved `--schema-version`, or the same
  value through `<APP>_FORMAT` or `<APP>_MAX_OUTPUT_BYTES`, writes its error on stderr, where it
  wrote the JSON envelope to the stdout the protocol or the delegated tool owns. A bad
  `--format` resolves no format, so its error is the envelope on the last line of stderr;
  otherwise it follows the resolved format, the plain-text error under `--format plain`. Every
  other command keeps the envelope on stdout, and the exit code stays `2` (REQ-C-031,
  REQ-C-032, D-18) (#511)
