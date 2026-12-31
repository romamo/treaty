### Fixed

- An `INVALID_EXIT` refusal of a raised `treaty.Exit` whose `context` holds a value with no
  JSON form, such as a NaN, now says so in `error.message` (`raised NOT_FOUND with a value
  in its context that has no JSON form: ...`), where it read the same as a refusal of the
  `Exit`'s `data`. A refusal of the `data` keeps its text (#778)
