### Fixed

- A `treaty.External` inside a dataclass instance at any depth, as a value or a mapping key, in the context of a handler's `ParseError`, `Exit.ARG_ERROR` or `InputRequired` is refused with `INVALID_EXIT`, as a bare one is, instead of printing the dataclass's text with `External(value=...)` in it (#616)
