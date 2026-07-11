# Security Policy

## Supported Versions

Security fixes are made against the latest released version.

## Reporting a Vulnerability

Do not open a public issue for a suspected credential exposure, OAuth bypass,
data disclosure, or delivery-integrity defect. Use GitHub's private security
advisory mechanism for this repository. If that is unavailable, contact the
repository owner privately through the GitHub profile listed in `CODEOWNERS`.

Include the affected version, a minimal synthetic reproduction, expected and
actual behavior, and any mitigations already applied. Do not include tokens,
OAuth callbacks, Home Assistant backups, entity names, or health data.

## Operational Security

- Create a dedicated Google OAuth client and grant only the measurement-write
  scope requested by the integration.
- Store client credentials only in Home Assistant Application Credentials.
- Protect Home Assistant backups and rotate OAuth credentials after suspected
  disclosure.
- Keep Home Assistant and this integration updated. Review release notes before
  upgrading production systems.
