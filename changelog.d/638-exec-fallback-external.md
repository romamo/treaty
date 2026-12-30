### Fixed

- An `App(exec_fallback=)` raising a `ParseError` or an `InputRequired` whose context holds `treaty.External`, as a value at any depth or in a mapping key, now exits `INVALID_EXIT` instead of writing `"External(value='...')"` on stdout (#638)
