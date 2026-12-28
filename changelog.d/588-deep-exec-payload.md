### Fixed

- An `exec` line whose JSON payload nests a list 5,000 deep writes its envelope: the
  search for secret values under a credential name stops at the envelope's depth limit
  (32), as a value deeper than that is written cut. Such a line made `App.run` raise
  `RecursionError` and write no envelope. The `exec_fallback` still gets the payload
  as sent (#588)
