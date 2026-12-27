# Threat Model

## Protected Assets

Protected assets are pending body measurements, OAuth client credentials and
tokens managed by Home Assistant, queue metadata, HMAC fingerprints, Home
Assistant backups, and Google Health account access.

## Controls

| Threat | Control |
|---|---|
| Secret exposure | No secrets in Git, fixtures, logs, entity attributes, or diagnostics; secret scanning in CI. |
| OAuth abuse | Home Assistant Application Credentials, exact HTTPS redirect, OAuth state validation, and only health-metrics read/write scopes. |
| False cloud success | Verify each deterministic point by readback before deleting queued values. If Google forbids readback after returning a completed create operation, treat that completed operation as authoritative; never use this fallback for conflicts or incomplete operations. |
| Duplicate scale broadcasts | Persisted HMAC fingerprint retained for 90 seconds after verified delivery. |
| Restart or network loss | Persist before network I/O; per-point retries and reauthorization-pending state survive reloads. |
| Long-term local health-data retention | Purge verified values immediately after both points are confirmed; retain only an expiring fingerprint. The optional BLE receiver persists only the scale's internal RTC timestamp tuple in private `.storage`, never weight, impedance, or raw payloads. |
| Restart/reload phantom uploads | Ignore source events before Home Assistant is running and ignore initial `None`/`unavailable` state restorations. |
| Passive Bluetooth exposure | Optional BLE receiver is disabled by default, uses passive Home Assistant Bluetooth callbacks only (no GATT connections or inbound listeners), and logs only redacted decision categories. |

TLS and certificate validation are never disabled. No inbound service is opened
by this integration. A Home Assistant administrator and unprotected backups
remain trusted because they can access pending queue data and OAuth storage.
