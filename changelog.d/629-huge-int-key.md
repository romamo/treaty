### Fixed

- An error context holding a mapping keyed by an int too long for `str()` (over 4300
  digits) is written with that key spelled `an integer of N bits`, as such a value
  already is. A handler raising `ParseError(context={"n": {10**5000: 1}})` made
  `App.run` raise `ValueError` off a terminal instead of writing its envelope (#629)
