### Security

- A handler's `AuthFailure` or `TraversalStopped` has the run's secret values
  `[REDACTED]` in `error.hint`, and an `AuthFailure` in `error.required_permission`, as
  the same envelope's suggestion, detail and `fix_required` do since #624. They were
  written as given, so a secret flag's value quoted in them reached stdout in JSON.
  `error.refresh_command` stays verbatim: it is a command to run, and the same value as
  `error.fix_command` (#679)
