# Architecture

## Flow

```text
Mi Body Composition Scale 2
  -> Xiaomi BLE and Bodymiscale source sensors
  -> mi_scale_google_health
  -> persistent SQLite queue
  -> Google Health POST
  -> Google Health GET verification
```

The integration is designed for one person. Home Assistant keeps source-entity
history and all metrics that its source integrations expose. This component
sends only weight and body-fat percentage to Google Health.

## Measurement and Delivery

1. A changed or repeated weight report starts a 30-second correlation window.
2. A changed or repeated body-fat report observed within that window completes
   the measurement. The reports may arrive in either order; an incomplete
   pending weight is discarded when its dedicated 30-second timer fires.
3. The component validates values, normalizes weight, preserves the source
   event timestamp and stores the measurement before network I/O.
4. It creates deterministic weight and body-fat points through the Google
   Health collection endpoint.
5. It reads each named point back and compares its ID, metric value, physical
   timestamp, and UTC offset before marking the point delivered. If a completed
   create operation is followed by a forbidden (`403`) readback, that completed
   operation is used as the delivery confirmation.
6. A `409`, pending operation, or temporary `404` during verification remains
   retryable and never uses the completed-operation fallback. OAuth failures
   move work to `reauth_pending`; successful reauthorization resumes it
   automatically.

## Storage and Deduplication

The SQLite queue stores weight and body-fat values only while one or both cloud
points remain unverified. When both are verified, it deletes those values and
stores only an HMAC fingerprint for 90 seconds. The fingerprint is based on the
configured source, 30-second capture bucket, and normalized weight.

Terminal non-OAuth failures retain their pending values rather than deleting a
measurement silently. Removing integration storage intentionally discards such
unsent work; create a Home Assistant backup first.

## OAuth

Home Assistant Application Credentials owns the OAuth client secret and token.
The integration requests only Google Health health-metrics read and write
scopes. Read access is used solely to verify points created by this integration.

No additional server, inbound listener, webhook, or message broker is used.
