# Architecture

## Status

The integration is designed for a single Home Assistant user. It has been
validated with a real scale measurement and normal operation does not require a
phone. The remaining operational responsibility is to keep Home Assistant,
Google OAuth settings, and the integration current.

## Selected Flow

```text
Mi Body Composition Scale 2
  -- passive BLE advertisement --> Home Assistant Xiaomi BLE integration
  -- weight, impedance, stabilization --> Bodymiscale integration
  -- weight, body fat, measured_at --> mi_scale_google_health custom integration
  -- durable queue and Google OAuth --> Google Health API
  -- weight and body fat -----------> Google Health / Fitbit experience
```

The first implementation targets one person. Home Assistant retains all available raw and calculated metrics locally. Google Health receives only the supported required measurements: weight and body-fat percentage.

## Components

| Component | Responsibility | Selection reason |
|---|---|---|
| Xiaomi BLE | Passive local capture of the scale's broadcast data. | Official Home Assistant integration; no Xiaomi cloud or phone required during normal operation. |
| Bodymiscale | Local calculation and Home Assistant entities for body-fat percentage and additional composition estimates. | Active, open-source Home Assistant integration that avoids duplicating its calculation engines in this project. |
| `mi_scale_google_health` custom integration | Canonical measurement assembly, validation, timestamp provenance, deduplication, persistent queue, OAuth lifecycle, and Google Health writes. | It uses Home Assistant config entries and storage without adding a Supervisor container, ingress endpoint, or open port. |
| Google Health API | Cloud destination for weight and body-fat points. | Current official server API with write support for both required measurements. |

No custom Supervisor add-on is selected. The integration is intentionally a
standard custom component with no additional container, ingress endpoint, or
open listener.

## Measurement Lifecycle

1. Xiaomi BLE receives a broadcast from the configured scale. This must remain local and passive.
2. A stable-weight indication starts a measurement session. The custom integration records the Home Assistant event time as `measured_at`, snapshots the configured source identifiers, and waits at most 30 seconds for the matching Bodymiscale body-fat entity to update. A late body-fat event expires the pending session instead of being paired with an old weight.
3. The integration validates numeric range, unit normalization, source freshness, and one-person profile rules. Missing impedance or body-fat output makes the measurement ineligible for cloud upload; it is never replaced with fabricated data.
4. The integration creates one immutable canonical measurement and persists it before attempting network delivery. It keeps the physical UTC timestamp and the Home Assistant-configured UTC offset at that original instant, including daylight-saving changes.
5. The queue writes two independent Google Health data points, one `weight` and one `body-fat`, with the same `measured_at` and opaque client-provided data-point IDs.
6. A completed item remains in a short local audit record containing only opaque IDs, timestamps, state, and error category. It contains no measurement values or tokens.

## Timestamp Policy

The scale is expected to broadcast a live measurement rather than upload a historical on-device record. The default source timestamp is therefore the HA state-change event time that first confirms the stable measurement.

- Store `measured_at`, UTC offset at that instant, and timestamp provenance (`ha_stable_broadcast_capture`).
- Preserve this instant unchanged in Google Health `physicalTime` for both points.
- Store `received_at` separately for diagnostics, but never substitute it for `measured_at`.
- If a source integration exposes a device-originated timestamp, it may be used
  only when its provenance and timezone semantics are documented and tested.

## Deduplication And Reliable Delivery

Each accepted measurement receives an opaque observation UUID. The queue derives
two valid Google Health data-point IDs from it, one per data type. Repeated
`POST` requests reuse the same IDs. A `409` response is treated as a successful
idempotent create after an ambiguous prior request.

- A persisted HMAC fingerprint of scale identity, a 30-second timestamp bucket, weight, and impedance suppresses repeated BLE advertisements. The raw inputs and HMAC key are never logged. Distinct complete sessions with the same available fingerprint inside that window are intentionally treated as duplicates for this one-person deployment.
- Queue state is per data point: `pending`, `sent`, `retry_wait`, or `failed_terminal`.
- Persist the queue before any outbound request and after each point result, so a restart between the two writes resumes safely.
- Retry network errors, `429`, and retryable `5xx` responses with capped exponential backoff and jitter.
- Home Assistant's OAuth2 session refreshes an expired access token before a request. A revoked or invalid refresh token becomes a terminal queue state, and the integration requests Home Assistant reauthentication without indefinite retries; target-HAOS validation must prove the real flow.
- Validation errors and unsupported Google responses are terminal and do not silently drop the local measurement. They create a redacted Home Assistant repair/diagnostic state.
- Internet loss leaves measurements queued locally. Operators must protect Home
  Assistant storage and backups and monitor the integration after a prolonged
  outage.

## OAuth And Secret Handling

The integration will use the Google OAuth 2.0 authorization-code flow with `access_type=offline`, CSRF `state` validation, and only this normal-runtime scope:

`https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.writeonly`

- Use Home Assistant Application Credentials and its OAuth facilities; do not implement a parallel raw-credential store in the deployed component. Client credentials and refresh tokens remain outside Git, fixtures, diagnostics, entity attributes, and logs.
- Do not request Google Health read access in routine operation. A temporary read scope requires separate explicit approval for an acceptance test.
- Use the existing authenticated Home Assistant HTTPS callback path only if the instance already has a suitable external HTTPS URL. Do not expose a new public service or port to make OAuth work.
- If the existing URL cannot satisfy Google redirect validation, Phase 7 must stop and present authorized setup alternatives. It must not weaken TLS, certificate validation, or redirect validation.
- Home Assistant backups that include configuration or OAuth data are sensitive and must be protected and retained according to the rollback plan.

## Local Data And Privacy

Home Assistant retains the following whenever source data permits it: weight, impedance, body-fat percentage, water, muscle mass, bone mass, visceral fat, BMI, BMR, and metabolic age. Calculated values remain estimates and are not medical advice.

- Entity history is the local health-data record; the custom integration does not duplicate values into logs.
- Logs contain operation category, opaque observation ID, queue state, and HTTP class only. They never contain body measurements, scale MAC address, OAuth codes, access tokens, refresh tokens, client secret, or full request/response body.
- MQTT is not selected as an internal transport in the first architecture. Mosquitto remains available but will not carry personal health payloads unless a later ADR explicitly approves an authenticated, ACL-restricted topic design.

## Rollback And Backup

Before any deployment, create a Home Assistant backup and record the exact native integrations, configuration entries, versions, and entities affected.

- Rollback disables or removes `mi_scale_google_health` and its configuration entry first; it does not delete local Home Assistant history or cloud data automatically.
- OAuth revocation and Google Health point deletion are explicit, separately authorized actions.
- Queue data and integration configuration must be included in the documented Home Assistant backup/restore procedure.
- Version pinning, changelog review, and a rollback version are required before upgrades.

## Operational Limits

- The integration deliberately does not publish raw health data through MQTT or
  a webhook.
- An OAuth credential revocation requires Home Assistant reauthentication.
- Removing the integration storage discards unsent queue items; create a Home
  Assistant backup before removal or upgrade.
- Google API and OAuth policy changes can require a release and a new consent
  flow. Review release notes before updating a production installation.
