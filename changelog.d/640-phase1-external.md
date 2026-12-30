### Fixed

- An args `__post_init__` or a scalar's `parse=` raising a `ParseError` whose context, or a collected error's, holds `treaty.External` now exits `INVALID_EXIT` instead of exiting 2 `ARG_ERROR` with `"External(value='...')"` in the envelope (#640)
