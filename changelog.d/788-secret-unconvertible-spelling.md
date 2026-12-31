### Fixed

- A secret whose value has no JSON form, such as a `collections.deque` or a
  `types.MappingProxyType` from a scalar's `parse=`, has its value, `str` and `repr`
  spellings redacted, and the run writes its envelope, instead of `App.run` crashing
  with a `SchemaError` traceback (#788)
