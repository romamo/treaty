### Security

- `treaty[mcp]` and `treaty[tiktoken]`: the lock file moves `opentelemetry-api` (through
  `mcp`) to 1.46.2, past two denial-of-service fixes in trace-context parsing
  (GHSA-xcq7-p3pf-p88h, GHSA-mf5v-w3w3-f6cg), and `certifi` (through `tiktoken`) to
  2026.11.20, without the compromised emSign roots (GHSA-6q48-6c7w-9gw2). The extras never
  pinned either package, so a new install already gets a fixed one; in an environment
  installed earlier, upgrade `opentelemetry-api` to 1.45.2 or later and `certifi` to
  2026.10.19 or later. treaty without extras has no dependencies and is not affected
