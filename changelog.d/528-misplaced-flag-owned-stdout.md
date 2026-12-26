### Fixed

- An unknown or misplaced flag before the path of `mcp serve` or a passthrough command, such
  as `--bogus mcp serve` or `--project /tmp mcp serve`, writes its error on stderr, where it
  wrote the JSON envelope to the stdout the protocol or the delegated tool owns. It follows
  the resolved format, the plain-text error under `--format plain`; every other command keeps
  the envelope on stdout, and the exit code stays `2` (D-18) (#528)
