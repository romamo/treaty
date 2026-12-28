### Fixed

- An error context holding a mapping with a key JSON can't spell, such as a tuple, at any
  depth, prints that key as its text on the stderr line at a terminal, as the JSON envelope
  does. A handler raising `ParseError("bad", context={"where": {(1, 2): "x"}})` made
  `App.run` raise `TypeError` instead of writing the error line; keys JSON spells print as
  before (#591)
