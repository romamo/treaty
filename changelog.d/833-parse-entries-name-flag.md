### Fixed

- When a scalar's `parse=` raises a `ParseError` whose `errors=` entries name no flag,
  each entry now names the flag, and the flag is no longer also reported as
  "missing required option" next to them. An entry that names its own flag keeps it
  (#833)
