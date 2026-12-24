### Security

- Output: a credential nobody declared is `[REDACTED]` in what a library prints and in the text of an exception no handler caught, on stderr and in the envelope's `THIRD_PARTY_STDOUT` warning and `HANDLER_CRASHED` error, when it is written under its name (`Cookie: ...`, `?token=...`), as a bearer token, or as a password in a URL; before, only declared secrets were (REQ-F-051)
