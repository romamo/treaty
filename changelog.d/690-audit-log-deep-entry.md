### Fixed

- `audit-log` skips a stored entry nested more than 400 arrays and objects deep, which
  has no JSON form to write, and counts it with the unreadable lines in its
  `AUDIT_LINES_UNREADABLE` warning, whose message now says the lines can't be read or
  written; the other entries are written. An entry nested 5,000 levels deep, or a few
  hundred objects deep, ended the command in `HANDLER_CRASHED` from a `RecursionError`:
  redacting a command's data now walks one frame per level and stops at that depth
  (#690)
