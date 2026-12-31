### Fixed

- `ErrorDetail.to_json` bounds its `errors` entries by one 10,000-value budget in total,
  not one per entry: past it each entry stays a mapping of its keys, its values cut to
  `...`, so an envelope with many large entries stays bounded; an entry under the budget
  is written as before (#751)
