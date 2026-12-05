### Fixed

- Contributors: a public API baseline (`tests/data/public_api.released.json`) older than
  the newest stable release in CHANGELOG.md no longer lets that release's `### Breaking`
  entry excuse a new removal; only the unreleased section and `changelog.d/` fragments
  do. The failure names the newest release and the one refresh command, a stale baseline
  with only added entries still passes, a pre-release heading doesn't make it stale, and
  a malformed release heading fails the check (#481)
