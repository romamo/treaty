### Fixed

- A secret argument or setting holding a registered scalar whose `serialize=` raises no
  longer escapes `app.run` as a traceback while its spellings are learned, including the
  redaction of settings a `__post_init__` refuses: the value is walked as plain values
  instead, its whole `str` and `repr` still redacted (#786)
