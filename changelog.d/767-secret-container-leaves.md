### Fixed

- A secret argument or setting whose value holds its containers in a `deque`, a
  `MappingProxyType`, a dict view or another mapping or collection no longer hangs the run
  when they are shared many times over: the redactor walks those too, each once, as it
  walks a list or a dict, so a large one is spelled by its leaves. A str, bytes,
  bytearray, memoryview or range stays one leaf, spelled by its text, and so does a
  collection whose items raise when read (#767)
