### Fixed

- Two registered scalars whose `serialize=` results convert into each other, or a chain of
  scalars and output adapters that comes back to one already converting the value, no
  longer recurses until `RecursionError`: the value is refused as `INVALID_OUTPUT` in data,
  or `INVALID_EXIT` in an exit's context, naming the scalar or adapter the chain returns
  to. A caught record `Exit`'s data holding such a value, or a value whose output adapter's
  `dump` alternates between subclasses of its base, is refused the same way. A chain that
  ends in a JSON form still converts (#820)
