### Added

- A coroutine a handler called and never awaited, such as `deploy()` without `await`, is
  an `UNAWAITED_COROUTINE` warning naming it, in `def` and `async def` handlers alike
  (REQ-F-049, D-20). The exit code and `ok` stay as the handler made them, and Python's
  own `RuntimeWarning` is still written. It covers a coroutine Python frees during the
  handler call; one kept alive past the return is not reported (#507)
