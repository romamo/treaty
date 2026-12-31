### Fixed

- A `stdin_records=` record whose secret-named field holds containers shared many times
  over, such as a scalar's `parse=` that builds `x1 = [x0, x0]`, ..., `x32 = [x31, x31]`,
  no longer hangs the run: its whole `str` and `repr`, and those of its direct items, are
  spellings only when the value visits no more than 10,000 values and holds no cycle, and
  otherwise each leaf's text is, as for a secret argument. A cyclic secret field's leaves
  are now redacted too (#766)
