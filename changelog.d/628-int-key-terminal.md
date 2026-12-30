### Fixed

- An error context whose top-level key isn't text, such as an int, an int too long for
  `str()`, or a tuple, prints that key on the stderr line at a terminal as the JSON envelope
  spells it. A handler raising `ParseError("bad", context={5: "x"})` made `App.run` raise
  `TypeError` instead of writing the error line; a secret-named key is still redacted (#628)
