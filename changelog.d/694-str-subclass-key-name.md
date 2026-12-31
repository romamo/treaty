### Fixed

- A mapping key that is a `str` subclass whose own `__str__` returns other text, such as
  `"x"` for a key holding `"password"`, no longer has its value written in clear in an
  error's stderr lines, an `exec_fallback` refusal's context, or an audit entry: the key
  is a secret name when either its text or its `str` is one (#694)
