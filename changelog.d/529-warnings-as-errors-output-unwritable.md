### Fixed

- `--warnings-as-errors` fails a passthrough command whose `--output` file cannot be
  written: the `OUTPUT_UNWRITABLE` warning came after the run was settled, so it exited 0;
  it now exits 1 with `WARNINGS_AS_ERRORS`, and the audit log entry lists the warning
  (REQ-O-025) (#529)
