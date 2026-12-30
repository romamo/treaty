### Fixed

- A `treaty.External` inside a dataclass instance at any depth, as a value or a mapping key, in the context of a handler's `ParseError`, `Exit.ARG_ERROR` or `InputRequired` is refused with `INVALID_EXIT`, as a bare one is, instead of printing the dataclass's text with `External(value=...)` in it. A dataclass or mapping key that reaches more than 10,000 dataclasses and containers is refused the same way, since nothing past that proves it holds no External (#616)
