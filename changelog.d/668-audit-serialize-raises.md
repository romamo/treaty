### Fixed

- With the audit log on, an audited argument whose registered scalar's `serialize=`
  raises is written in the audit entry as `[UNPRINTABLE]`, and the run writes its
  envelope with its own exit code, instead of `App.run` crashing with the
  `serialize=` error's traceback (#668)
