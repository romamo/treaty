### Fixed

- A `ParseError` after start, or a precondition's, with a secret flag in the run, judges
  two context keys the same by the text they are written as, not by how `json.dumps`
  spells them: `{True: 1, "true": 2}` and `{None: 1, "null": 2}` keep both keys
  unsuffixed in the envelope and on the plain stderr lines, and `{True: 1, "True": 2}`
  writes the later key as `True#2` on the plain lines too, where they read `True: 1` and
  `True: 2`. `{1: "a", "1": "b"}` still gives `1` and `1#2`. Below the top level, where
  the plain line writes `True` as `true` and `None` as `null`, a key clashing with either
  spelling is still suffixed: `{"outer": {True: 1, "true": 2}}` gives `true#2` (#825)
