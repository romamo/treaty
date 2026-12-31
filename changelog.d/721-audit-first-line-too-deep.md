### Fixed

- Writing an audit entry no longer fails when the log's first line is nested so deep
  that decoding it overflows the stack, such as 16 KiB of `[` read on a small thread
  stack: the rotation check counts that line as unreadable and goes by the file's
  modification time. A `RecursionError` escaped the run (#721)
