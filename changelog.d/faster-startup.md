### Changed

- Startup: a run of an app command no longer builds the built-in commands (`doctor`,
  `status`, `completion`, and the rest) or loads the modules only they, or a feature the app
  does not declare, need. A built-in is built when it is first read, as by the manifest or
  the root `--help`
