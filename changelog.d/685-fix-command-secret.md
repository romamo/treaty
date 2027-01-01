### Security

- A handler's `treaty.Exit` whose `fix_command` holds one of the run's secret values, such
  as `fix_command="probe exit --token " + args.token`, is refused with `INVALID_EXIT`,
  naming the field and not the value: redacted, the command could no longer run. It was
  written to `error.fix_command` as given, so the secret reached stdout. A `stdin_records=`
  record's Exit keeps its `fix_command` with the secret written `[REDACTED]` (#685)
