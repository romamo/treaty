### Fixed

- An error context of containers shared many times over is written at once: each walk
  over an error's or a warning's context, a declared exit's included, or the parameters
  an audit log entry records, to make it JSON or to redact it, and each walk that makes a
  `ctx.log` field JSON, writes what is past 10,000 values as `...`, as it writes what is
  past the depth limit, never as a value left unredacted; each list, mapping, or other
  container counts as one of those values, as each item in it does. The check for
  `treaty.External` walks a container again only where it is met nearer the top. A
  command's data is never cut: an `exec_fallback` result and the entries `audit-log`
  reads back are redacted in full. A chain `x1 = [x0, x0]`, ..., `x31 = [x30, x30]` holds
  no cycle, so neither the depth limit nor the cycle cut stopped a walk from reaching
  `x0` 2**32 times, and the run hung with no envelope (#598)
