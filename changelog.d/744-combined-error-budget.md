### Fixed

- A `ParseError.combine` raised in an args `__post_init__` whose entries hold more than
  10,000 values in total writes its envelope: the entries of `error.errors` share the
  walk's budget, and past it each entry stays a mapping of its keys with its values cut
  to `...`, as a single error's context is. The entry itself came back as `...`, so
  `--format json` and `ndjson` wrote no envelope and the plain lines crashed (#744)
