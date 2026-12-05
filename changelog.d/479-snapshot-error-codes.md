### Fixed

- Contributors: the public API snapshot lists the framework `error.code` and warning codes
  treaty emits (`error_codes`, `warning_codes`), read from `src/treaty` by an AST scan,
  so renaming or dropping one such as `SCHEMA_DRIFT_DETECTED` fails CI without a
  `### Breaking` entry, as docs/api.md says it should; a new code still passes (#479)
