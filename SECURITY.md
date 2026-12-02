# Security

Please report vulnerabilities privately, not in a public issue: use GitHub's private vulnerability
reporting (Security tab, "Report a vulnerability") or contact the maintainer (Amir Tal, the
repository owner) privately through GitHub. Include the version, steps to
reproduce and the impact you see. You will get an acknowledgement within seven days.

Relevant areas:

- **Run configurations execute code.** `adapter.kind: python` imports and runs the named factory.
  Run only configurations you trust.
- **Secrets.** Options that look like secrets are refused unless they name an environment variable.
  Error text is redacted before it is stored, but redaction is a safety net, not a guarantee.
- **Report integrity.** `keptproof verify` detects changes to outputs after a run, provided the
  manifest itself is kept somewhere trusted. It is not a signature.
- **Untrusted text in reports.** Assistant replies and record attributes are escaped in HTML.

keptproof is alpha software for test environments. The only mode that reads real records is monitoring, which runs
inside the organisation on an export of its own referral records, reads no conversation content and pseudonymises
every identifier ([docs/monitoring.md](docs/monitoring.md)). Do not put real people's data into any other mode.
