### Fixed

- A secret argument or setting whose value holds containers shared many times over, such
  as a scalar's `parse=` that builds `x1 = [x0, x0]`, ..., `x32 = [x31, x31]`, no longer
  hangs the run: the redactor walks each container once, takes each leaf's text as a
  spelling, and takes the value's whole `str`, `repr` and JSON form only when they visit
  no more than 10,000 values, so a smaller secret is redacted as before and no spelling is
  ever cut. The effective settings are converted with the same 10,000-value budget, so
  such a setting is written cut, `...` past the budget, in `--show-config` (#665)
