### Fixed

- A namedtuple subclass whose own `__iter__` yields its items in another order than its
  fields is redacted field by field in storage order. Its items were named in the order
  `__iter__` gave them, so a `token` field's value was written as it was under another
  field's name, and the rebuilt namedtuple had its values under the wrong fields (#602)
