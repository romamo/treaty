### Fixed

- An `INVALID_EXIT` refusal of a raised `treaty.Exit` whose `data` has no JSON form, such
  as a NaN, now names the refused value in `error.context.path`, spelled as an
  `INVALID_OUTPUT` refusal spells it (`v[1]`), a key that is a secret value still redacted.
  A refusal of the `Exit`'s `context` names no path, as before (#776)
