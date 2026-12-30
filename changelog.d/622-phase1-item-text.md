### Fixed

- When several phase 1 errors are reported together, such as a scalar's `parse=` failing
  on two flags, an item whose message or suggestion is not text, such as
  `ParseError("refused", suggestion=456)`, is refused with the exit 1 `INVALID_EXIT`
  envelope a lone such error gets. It went out in the exit 2 `ARG_ERROR` envelope's
  `errors` as a number (#622)
