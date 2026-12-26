### Fixed

- `--validate-only` on a `stdin_records=` command returning `Batch[T]` reads and checks its records as a real run does, so a malformed record exits `2` with `ARG_ERROR` naming its line instead of reporting the batch valid; the handler still never runs (#543)
