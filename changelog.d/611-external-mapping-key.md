### Fixed

- A handler raising a `ParseError`, an `InputRequired` or `Exit.ARG_ERROR` whose context holds `treaty.External` as a mapping key, at any depth, now exits `INVALID_EXIT` instead of writing the key as `"External(value='...')"` on stdout (#611)
