### Fixed

- A member of an `Enum` with a dataclass mixin in a handler's data, or in a `treaty.Exit`'s
  data, no longer ends the run with an uncaught `TypeError` and no envelope: it is written
  as any member is, as its value, here the dataclass as an object. In an `Exit`'s context
  it is now that object too, as a dataclass there is, not its text (`"P(x=1)"`). A member
  whose value has no JSON form, or is the member itself, is refused with `INVALID_OUTPUT`
  naming its path (`INVALID_EXIT` in an `Exit`). Plain, `IntEnum` and `StrEnum` members are
  written as before (#712)
