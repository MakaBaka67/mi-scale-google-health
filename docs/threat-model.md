# Threat Model

## Scope

The protected assets are body measurements, composition estimates, scale identity, OAuth client credentials, authorization codes, access tokens, refresh tokens, queue metadata, Home Assistant backups, and Google Health account access.

## Threats And Controls

| Threat | Impact | Primary controls | Residual risk |
|---|---|---|---|
| Secret committed or logged | Account takeover and health-data disclosure | `.gitignore`, secret scanning, no real fixture credentials, redacted logs, no request/response-body logging | Human error; review and secret rotation remain required |
| OAuth redirect or CSRF attack | Token theft or unauthorized consent | Home Assistant Application Credentials callback/state handling, exact redirect URI, existing HTTPS frontend, TLS validation | Initial OAuth configuration remains sensitive |
| Refresh token theft from HAOS or backup | Persistent cloud-account access | Least-privilege write scope, restricted local access, protected backups, revoke/rotate procedure, no token in entity attributes | HAOS storage is not treated as cryptographically secret from an administrator |
| A local administrator, Supervisor compromise, or unprotected backup reads the restricted OAuth file. | Persistent cloud-account access | Use `0700`/`0600` atomic local storage, protect HAOS administration and backups, document that this is not encryption at rest, and stop deployment if that trust assumption is unacceptable. | Local root or backup access remains trusted. |
| BLE replay, spoof, or repeated advertisements | False or duplicate health records | Scale identity allowlist, stable-event requirement, freshness window, HMAC dedup fingerprint, one-profile plausibility validation | BLE broadcast authentication is limited; physical proximity remains a threat |
| MQTT or webhook exposure | Personal health data leak or injection | No MQTT or webhook health payload in initial design; no public listener | Future transport changes require an ADR and ACL/TLS design |
| Internet outage or API throttling | Delayed or lost data | Persistent queue before send, idempotent IDs, exponential backoff with jitter, visible terminal states | Long outage can exhaust configured capacity; alerts and backup required |
| Process or HAOS restart | Partial two-point write or queue loss | Persist state before/after each point, per-point states, deterministic IDs, startup recovery test | Filesystem corruption beyond Home Assistant recovery guarantees |
| Dependency or API change | Broken capture or delivery | Pinned dependencies, license review, vulnerability scan, changelog review, staged update and rollback version | Google Health API is new and may evolve |
| Sensitive values in diagnostics | Privacy harm | Log only opaque IDs, state, and error class; health metrics excluded from logs and diagnostic exports | Third-party components must be reviewed separately |

## Security Invariants

- TLS and certificate verification are never disabled.
- No health data service is exposed publicly for normal operation.
- Secrets never enter Git, fixtures, logs, entity attributes, MQTT topics, or webhook payloads.
- Runtime grants only the Google Health measurements write scope.
- No destructive cloud operation, token revocation, or data deletion occurs automatically.
- Backup restore and rollback procedures must be tested before deployment.
