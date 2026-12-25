### Added

- A command's manifest entry states its lifecycle (REQ-F-075): `introduced_in` when it
  declares `introduced_in=`, and `deprecated_in`, with `replacement` when it names one,
  when it declares `deprecated=Deprecated(...)`. A manifest with either says
  `schema_version` `3.22`; one without keeps the version it had, `3.19`, or `3.21` with
  a person-only command. `--schema` still lists `removed_in` as well. CI checks against
  cli-agent-spec v1.22.0, which allows the keys and makes REQ-F-075's criterion a check
  before release, met by `treaty audit --baseline` (#462)
