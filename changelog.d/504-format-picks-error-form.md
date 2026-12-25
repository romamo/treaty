### Fixed

- A passthrough command's failure or signal (`DELEGATED_EXIT`, `TIMEOUT`, `CANCELLED`) follows
  `--format`: under `--format plain` the plain-text error every other command prints, on
  stderr, where it wrote the JSON envelope whatever `--format` said. JSON mode, the default off
  a terminal, keeps the envelope on the last line of stderr, and the `--output` file gets the
  envelope in every mode. `treaty-mcp` writes its failures before serving (bad usage, an app
  that fails to load, a bound app, a closed stdin) and its `SIGINT`/`SIGTERM` in one format,
  as `mcp serve` does: `TREATY_FORMAT`, else JSON off a terminal, where it printed the
  failures as plain text and the signals as JSON. Stdout and the exit codes are unchanged
  (REQ-C-031, REQ-C-032, D-18) (#504)
