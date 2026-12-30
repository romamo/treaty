### Fixed

- A run no longer reports `UNAWAITED_COROUTINE` for a coroutine another run left in a reference cycle and the garbage collector freed during its handler: while a run is in its handler, a `gc.callbacks` entry marks the collecting thread, and a coroutine freed by a collection is reported in no run (#555)
