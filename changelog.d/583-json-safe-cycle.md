### Fixed

- An error context holding a container that holds itself is written with the cycle cut
  before the depth limit: where the container comes back inside itself it is `[CYCLE]`.
  An args `__post_init__` raising `ParseError(context={"loop": loop})` with
  `loop += [loop, loop]` doubled the work at each level, so the run hung and wrote no
  envelope (#583)
