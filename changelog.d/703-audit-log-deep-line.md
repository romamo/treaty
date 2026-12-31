### Fixed

- `audit-log` skips a log line nested so deep that decoding it overflows the stack, such
  as one 200,000 arrays deep, and counts it with the unreadable lines in its
  `AUDIT_LINES_UNREADABLE` warning; the other entries are written. It ended the command
  in `HANDLER_CRASHED` from a `RecursionError` (#703)
