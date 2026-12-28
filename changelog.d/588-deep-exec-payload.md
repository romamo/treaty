### Fixed

- An `exec` line whose JSON payload nests a list 5,000 deep writes its envelope: the
  search for secret values under a credential name walks the payload without recursing,
  still at any depth. Such a line made `App.run` raise `RecursionError` and write no
  envelope. The `exec_fallback` still gets the payload as sent (#588)
