### Fixed

- A handler's `treaty.Exit` whose `detail`, `suggestion` or `fix_required` isn't text,
  such as `detail=123`, is refused with `INVALID_EXIT` (exit 1, phase `execution`). The
  value went out as given, and one whose `__str__` raised made `App.run` raise and write
  no envelope (#686)
