### Security

- Logging: a credential a library writes in its own log record, such as `crumb = '...'`, `Cookie: ...`, `?token=...`, a bearer token, or a password in a URL, is `[REDACTED]` on stderr, at every level; before, only declared secrets were (REQ-F-051)
