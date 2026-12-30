### Fixed

- An audit log entry whose arguments hold containers shared many times over, such as a
  scalar's `parse=` that builds `x1 = [x0, x0]`, ..., `x32 = [x31, x31]`, is written at
  once: converting the arguments to JSON spends the same 10,000-value budget as their
  redaction, by the same rule, so a value under a secret-named key is written as
  `[REDACTED]` without being walked or counted, and nothing the redaction wrote in full
  before is cut. The run used to hang with audit logging on (#613)
