### Fixed

- Output security: a credential-named key holding an array of text and objects, such as
  `"token": ["tok-...", {"v": "tok-..."}]`, now masks the array's own text by its name, as
  `"token": ["tok-..."]` does, in `--format json` and `plain`, on success and in an exit's
  `data` alike; before, that text printed raw unless it was high-entropy. An array nested
  in it, as `"token": [["tok-..."]]`, masks its text by the same name, a nested object
  still follows its own keys' rule, the `public_key` rule applies as to an array of
  strings, and `Out(high_entropy=False)` still exempts the field (#566)
