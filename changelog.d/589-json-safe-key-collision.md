### Fixed

- An error context holding a mapping with two keys that print the same text, such as
  `{1: "a", "1": "b"}`, keeps both entries in the envelope, the later one under `1#2`
  (then `#3`, and so on), as the redaction walk already keeps them. The envelope wrote
  `{"1": "b"}`, dropping the entry for `1` without a sign (#589)
