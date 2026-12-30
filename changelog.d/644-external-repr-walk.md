### Fixed

- A `treaty.External` written by a value's text in the context of a handler's `ParseError`, `Exit.ARG_ERROR` or `InputRequired`, such as an Enum member's value or its own `__str__`, a `deque`, a `SimpleNamespace`, a `str` subclass a stderr line writes by its own `__str__` or `__format__`, a set a stderr line writes by its items' reprs, or an object whose own `__str__` or `__repr__` prints one, is refused with `INVALID_EXIT` instead of printing `External(value=...)`: the check makes the text such a value is written as and looks for an External's in it (#644, #645)
