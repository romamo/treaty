### Fixed

- A `stdin_records=` command returning `Batch[T]` reads and checks every record before its
  handler runs, from stdin, `--input-file`, or `input_lines` alike, so a malformed record
  exits `2` with `ARG_ERROR`, each malformed record in `error.errors` with its `line` and
  `field`, and no record is acted on, where it exited `1` with `RECORD_INVALID` after the
  records before it were acted on and their `results[]` were lost (REQ-C-037, REQ-C-006).
  An upstream failure or a crashing record type likewise ends such a run before the handler.
  The handler still iterates `ctx.stdin_records`; a streaming or other `stdin_records=`
  command keeps reading records as it goes (#526)
