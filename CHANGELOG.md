# Changelog

All notable changes are documented here.

## 0.1.5 - 2026-07-11

- Preserve the Home Assistant UTC offset at the measurement instant for Google
  Health sample times, including daylight-saving transitions.
- Expire a pending weight after 30 seconds and keep one-person deduplication
  within the same 30-second fingerprint window.
- Create new Google Health data points with `POST` and accept `409` as an
  idempotent result for an already-created deterministic point.
- Add redacted diagnostics for setup, correlation, OAuth, queueing, delivery,
  retries, and reauthentication.
