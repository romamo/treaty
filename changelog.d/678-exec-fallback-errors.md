### Fixed

- An `exec_fallback` that raises a `ParseError` collecting several errors gets every one
  back in the envelope's `errors`, each redacted of the line's secret values as the
  top-level error is. Only the top-level error came back, the rest dropped without a word,
  so a collected error with `treaty.External` in its context, or one whose suggestion is
  not text, was never refused with `INVALID_EXIT` either (#678)
