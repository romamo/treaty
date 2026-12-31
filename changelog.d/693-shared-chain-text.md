### Fixed

- A dataclass, tuple, list, dict, or set that treaty makes text of in an error's, a
  warning's, or a log's context, a mapping key such as a tuple included, is written at
  once however often it shares a part: its text is built part by part, as `str()` writes
  it, and what is past 10,000 parts is cut as `...`. A dataclass counts when its
  `__repr__` is the one `dataclasses` wrote; any other `__str__` or `__repr__` runs as it
  is. One nested deeper than the interpreter's recursion limit is `[UNPRINTABLE]`, as
  `str()` finds it. `str()` of a chain `x1 = D(x0, x0)`, ..., `x31 = D(x30, x30)`, or of a
  tuple key `k1 = (k0, k0)`, ..., spelled `x0` 2**31 times, and the run hung with no
  envelope (#693)
