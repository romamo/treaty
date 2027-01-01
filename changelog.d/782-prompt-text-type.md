### Security

- `ctx.prompt`, `ctx.confirm` and `ctx.attest` refuse a prompt text that isn't `str`, and
  `ctx.attest` an `expected` that isn't, with `RegistrationError` naming the type alone
  (``ctx.confirm(text=) takes text, got Pair``), so the run ends with `HANDLER_CRASHED`
  (exit 1), `--yes` or not. A namedtuple prompt was quoted with its repr in the
  `INPUT_REQUIRED` and `PERSON_REQUIRED` messages, writing a secret-named field's value
  such as `Pair(token='hunter2', n=1)`, and a non-text `expected` crashed with
  `AttributeError`. A `str` subclass is still text (#782)
