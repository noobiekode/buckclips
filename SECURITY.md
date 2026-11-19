# Security Policy

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

Report vulnerabilities privately through GitHub's private vulnerability reporting: open the repository's **Security** tab and click **Report a vulnerability**.

Please include:

- the affected version or commit;
- steps to reproduce;
- the impact you expect.

We aim to acknowledge reports within 72 hours and to agree on a disclosure timeline with you.

## Scope

Things we treat as security issues:

- Leaking API keys, for example into logs, artifacts or error messages. Keys are redacted at every output sink (ADR 0020); a leak past that is a bug.
- Command or filter injection through URLs, file names, titles or chat content passed to FFmpeg or a shell.
- Path traversal when writing workspace files.
- Server-side request forgery or unauthenticated access in `buckclips serve` (Phase B).

## Supported versions

Until 1.0, only the latest release receives security fixes.
