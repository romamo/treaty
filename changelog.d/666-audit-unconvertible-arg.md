### Fixed

- With the audit log on, an audited argument with no JSON form, such as a list that
  holds itself or a `float("nan")` from a scalar's `parse=`, is written in the audit
  entry as `[UNPRINTABLE]`, and the run writes its envelope with its own exit code,
  instead of `App.run` crashing with a `SchemaError` traceback (#666)
