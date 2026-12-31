### Fixed

- `stdin_records=`: a record whose secret-named field holds nested arrays or mappings, such
  as `{"api_token": [["hunter2222"]]}` or `[{"key": "hunter2222"}]`, now adds each value
  inside them, at any depth, to the run's redactor, so a message or log line that quotes the
  inner value alone writes it as `[REDACTED]`; a value nested past the recursion limit, or
  one a scalar's `parse=` built to hold itself, is walked without crashing (#577)
