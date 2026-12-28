### Fixed

- A run still in its handler, such as one a timeout abandoned, no longer keeps a later run's `warnings.showwarning` hook installed once a `catch_warnings` took its own hook off: each hook counts the runs that entered under it, and the last of them puts back the hook it replaced (#556)
