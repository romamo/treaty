### Fixed

- A value read from an environment variable that fails with several errors, such as an
  object flag with two bad fields or a scalar's `parse=` raising a `ParseError` with
  `errors=`, reports each of them, every one naming the variable in its message and as
  `source` in its context. Only the combined top-level message was written before, and a
  malformed `errors` entry from a scalar's `parse=` went out as `ARG_ERROR` rather than
  being refused with `INVALID_EXIT` (#824)
