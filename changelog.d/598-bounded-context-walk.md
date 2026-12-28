### Fixed

- An error context of containers shared many times over is written at once: each walk
  over it, to make it JSON or to redact it, writes what is past 10,000 values as `...`,
  never as a value left unredacted, and the check for `treaty.External` walks a container
  again only where it is met nearer the top. A chain `x1 = [x0, x0]`, ...,
  `x31 = [x30, x30]` holds no cycle, so neither the depth limit nor the cycle cut stopped
  a walk from reaching `x0` 2**32 times, and the run hung with no envelope (#598)
