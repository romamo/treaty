### Fixed

- A value whose class's metaclass raises when its name is read, or answers with no text,
  no longer ends the run in `HANDLER_CRASHED`: it is refused as `INVALID_OUTPUT` in a
  command's data, or `INVALID_EXIT` in an error's context, with a message that names no
  type, as a value or a dict key with no JSON form, one that contains itself, or an enum
  member whose value holds itself (#722)
