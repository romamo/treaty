### Fixed

- A handler raising `ParseError` with a context holding a container that holds itself
  gets its envelope at once: the check for `treaty.External` in that context no longer
  walks a container again inside itself. With `loop += [loop, loop]` it doubled its work
  at each level, so the run hung and wrote no envelope (#595)
