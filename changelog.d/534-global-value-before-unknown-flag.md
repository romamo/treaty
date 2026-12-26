### Fixed

- A bad global flag value followed by an unknown flag before the path of `mcp serve` or
  a passthrough command, such as `--max-output 100 --bogus ingest extract x`, writes its
  ARG_ERROR on stderr, where it wrote it on stdout, which the protocol or the tool owns
  (D-18): the command the words after the unknown flag name owns stdout for every early
  refusal, as the misplaced-flag error already read it. Other commands keep the envelope
  on stdout, and the exit code stays 2 (#534)
