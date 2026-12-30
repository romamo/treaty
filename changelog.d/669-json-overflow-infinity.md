### Fixed

- A JSON number that overflows to infinity, such as `1e999` or `-1e999`, is refused
  as the `Infinity` word already is, in an `exec` line, `--raw-payload`, and an object
  field, and a provided MCP tool call holding one, or `NaN`, exits `2` before its handler runs,
  so no bare `Infinity` is written into the audit log, which stays valid JSON (#669)
