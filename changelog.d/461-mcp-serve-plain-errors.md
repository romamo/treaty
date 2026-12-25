### Fixed

- `mcp serve` writes a failure before serving (a bad flag exits `2`), `SIGINT` (`130`), and
  `SIGTERM` (`143`) in the resolved format: under `--format plain` the plain-text error every
  other command prints, on stderr, where it wrote the JSON envelope whatever `--format` said.
  JSON mode keeps the envelope on the last line of stderr, stdout stays the protocol's, and a
  clean shutdown still writes nothing (REQ-C-032, D-18) (#461)
