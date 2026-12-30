### Fixed

- An error built from user code has the run's secret values `[REDACTED]` in its text
  fields, as in its message and context: a handler's `treaty.Exit` in `error.suggestion`,
  `error.detail` and `error.fix_required`, a handler's `InputRequired` (such as
  `ctx.confirm(f"use {args.token}?")` off a terminal) in its message, context, suggestion
  and `fix_required`, and an exec_fallback `InputRequired` in its suggestion. They were
  written as given, so a secret flag's value reached stdout in JSON and the plain `hint:`
  line on stderr (#624)
