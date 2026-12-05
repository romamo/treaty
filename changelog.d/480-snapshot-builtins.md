### Fixed

- Contributors: the public API snapshot lists every built-in command and its own flags
  (`builtins`), read from the manifest of an app with every option that registers a
  built-in on, so removing a built-in such as `cleanup` or a flag such as
  `--confirm-destructive` fails CI without a `### Breaking` entry; a new built-in or
  flag still passes (#480)
