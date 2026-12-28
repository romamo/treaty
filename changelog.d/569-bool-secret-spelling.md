### Fixed

- `stdin_records=`: a record that fails `RECORD_INVALID` because a secret-named field holds
  a boolean, such as `{"api_token": true}`, no longer makes the run write every later `True`
  in its logs, stderr and messages as `[REDACTED]`: a boolean is no secret and adds nothing
  to the run's redactor, nor does a null item such as `[null]` (which blanked every `None`)
  or an array of only booleans and nulls such as `[true]` (which blanked every `[True]`),
  while a number in a secret-named field still does (#569)
