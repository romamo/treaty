### Fixed

- A `ParseError` after start, or a precondition's, whose context holds two keys JSON spells
  the same, such as `{1: "a", "1": "b"}` or `{True: 1, "true": 2}`, with a secret flag in
  the run, writes the later key as `1#2` (then `#3`, and so on) on the plain stderr lines
  too, as #589 does without a secret flag. The plain lines read `1: a` and `1: b`, and the
  context the redaction walk read held two keys `json.dumps` writes as `"1"` (#681)
