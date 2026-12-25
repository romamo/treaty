### Fixed

- Docs: the reference and the stability chapter of the tutorial say that `treaty audit
  --baseline` exits 79 (`AUDIT_FAILED`) on a removed command, flag, or exit code only with
  `--strict`, and that without it the finding is reported and the exit stays 0, so a CI
  step written from them no longer passes on a removal (#505)
