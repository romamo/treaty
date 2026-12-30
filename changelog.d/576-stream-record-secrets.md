### Fixed

- `ctx.run(stream=True)`: a streamed child's lines are redacted of the secrets the run has
  learned from its `stdin_records=` records without copying them or compiling a pattern
  over them for each child, so a handler that streams a child per record over thousands
  of records stays linear. A secret learned on another thread while a child streams is
  still held back at a line split and replaced whole (#576)
