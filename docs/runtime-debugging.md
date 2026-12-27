# Runtime Debugging

Enable debug logging only for `custom_components.mi_scale_google_health` during
a controlled normal weighing. Logs report source-state presence and type,
event type, listener order, relative correlation freshness, queue state, operation
category, verification comparison result, retry delay, and reauthorization.

At the normal log level, source values, timestamps, and entity IDs stay
redacted. When the integration logger is explicitly set to `DEBUG`, source
event and snapshot lines additionally include the configured entity ID, raw
state value, unit, `last_changed`, `last_updated`, `last_reported`, and the event
and observation times. This is
intended for a short, private diagnostic run; do not share that log because it
contains personal health data. OAuth codes, tokens, credentials, headers, and
request/response bodies remain redacted even at `DEBUG`.

The same opt-in detail is included after correlation for the canonical
measurement (`weight_kg`, `body_fat_pct`, measurement/receipt times, and UTC
offset) and when a queued point is sent. This makes unit conversion,
timestamp preservation, persistence, retry, and restart behavior traceable
without printing the HTTP payload.

The source diagnostics use value-free categories. `value_kind` is one of
`missing`, `unknown`, `unavailable`, `numeric`, `non_numeric`, or `non_finite`;
`unit_kind` only names known units. `event_type` distinguishes a changed state
from `state_reported`, which Home Assistant emits when an entity writes the same
state and attributes again. `event_time_relation` compares the event with that
latest observation. The actual event and state timestamps are printed only in
the explicit debug mode described above.

For correlation, `freshness` is `missing`, `no_pending_weight`,
`before_pending_weight`, `within_window`, or `outside_window`; the source
snapshot also reports `pending_weight_freshness` as `none`, `future`,
`within_window`, or `outside_window`. A weight event with
`before_pending_weight` means the latest body-fat observation is more than 30
seconds older than the weight. A body-fat observation up to 30 seconds before or
after the weight is accepted because source sensors may be written in either
order. If no fresh body-fat report appears, the dedicated expiry timer logs
`reason=pairing_window_elapsed`, clears the pending weight, and leaves the queue
empty; this means the run never reached Google delivery. Correlation lines also
include the body-fat minus weight `delta_seconds` (or
`not_applicable`/`unknown`).

Delivery diagnostics distinguish `create_then_verify` from
`verification_only`, record whether the create operation was completed, and
report a value-free verification result such as `match`, `point_name_mismatch`,
`physical_time_mismatch`, `utc_offset_mismatch`, or `metric_value_mismatch`.

A successful delivery has this redacted sequence:

1. measurement accepted by the persistent queue;
2. create request accepted or conflict observed;
3. named point verified by readback;
4. both points complete and measurement values purged.

If a `POST` operation is explicitly complete and its following `GET` returns
`403`, the log shows `create_confirmed=True`,
`category=verification_forbidden`, and `queue_action=mark_sent`; that is the
intentional completed-operation fallback. A `403` without a confirmed create,
or any other verification result, remains subject to the normal retry or
terminal policy.

`verification_not_ready` is retryable. `oauth_reauthorization_required` keeps
the queue item in `reauth_pending` until Home Assistant completes the standard
reauthorization flow.

When the optional passive BLE receiver is enabled, debug logs from
`custom_components.mi_scale_google_health.ble_receiver` report only redacted
frame and decision categories (`frame_kind`, `decision`, `has_impedance`,
`stabilized`, `auto_reset_scheduled`). Raw weights, impedances, MAC addresses,
RTC values, and payloads are never written to logs. Source events ignored during
startup or reload log `reason=hass_not_running`, `reason=initial_state_restore`,
`reason=unavailable_recovery`, or `reason=body_fat_not_observed_live`.
