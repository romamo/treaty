### Fixed

- A member of an `Enum` with a dataclass mixin in a handler's data, or in a `treaty.Exit`'s
  data or context, no longer ends the run with an uncaught `TypeError` and no envelope: it
  is written as any member is, as its value, here the dataclass as an object. A member
  whose value has no JSON form is refused with `INVALID_OUTPUT` naming its path. Plain,
  `IntEnum` and `StrEnum` members are written as before (#712)
