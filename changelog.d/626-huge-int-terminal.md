### Fixed

- At a terminal, a handler error whose context holds an int too long for `str()` (past
  the interpreter's 4300-digit limit) writes the stderr error line, the int spelled
  `an integer of N bits` as the JSON envelope spells it, as a value at any depth or a
  nested mapping key. `App.run` raised `ValueError` instead, with `--format plain` too (#626)
