### Fixed

- A dataclass used as a mapping key in a `ctx.warn` context or an error's context no
  longer prints a credential-named field in clear on stderr: the key is written masked,
  `Box(name='b', password='[REDACTED]')`, or `[REDACTED]` whole when its class writes its
  own `__repr__` or `__str__`, as such a value is there since #745; two keys that mask
  alike stay apart as `#2`. The envelope on stdout keeps its text (#770)
