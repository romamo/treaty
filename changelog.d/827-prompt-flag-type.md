### Fixed

- `ctx.prompt(flag=)`: a flag that isn't text, such as a namedtuple holding a token, is
  refused by its type name, `ctx.prompt(flag=) takes text, got Pair`, and no longer writes
  its repr, values included, in the refusal; an unhashable one, such as a list, gets the
  same refusal instead of a bare `TypeError`. A `str` flag the command lacks is refused as
  before, and a `str` subclass still counts as text (#827)
