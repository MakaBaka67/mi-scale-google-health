# Runtime Debugging

Enable debug logging only for `custom_components.mi_scale_google_health` during
a controlled normal weighing. Logs report source-state presence and type,
listener order, relative correlation freshness, queue state, operation
category, verification comparison result, retry delay, and reauthorization.

At the normal log level, source values, timestamps, and entity IDs stay
redacted. When the integration logger is explicitly set to `DEBUG`, source
event and snapshot lines additionally include the configured entity ID, raw
state value, unit, `last_changed`, `last_updated`, and the event time. This is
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
`unit_kind` only names known units. `state_changed=false` means Home Assistant
reported an attribute-only update. `event_time_relation` describes whether the
event was observed before, at, or after the state update. The actual event and
state timestamps are printed only in the explicit debug mode described above.

For correlation, `freshness` is `missing`, `no_pending_weight`,
`before_pending_weight`, `within_window`, or `outside_window`; the source
snapshot also reports `pending_weight_freshness` as `none`, `future`,
`within_window`, or `outside_window`. A weight event with
`before_pending_weight` leaves the weight pending until a body-fat event arrives
inside the 30-second window. If no body-fat event appears, the log will show the
periodic source snapshot and the queue will remain empty; this means the
problem is upstream of Google delivery. Correlation lines also include the
body-fat minus weight `delta_seconds` (or `not_applicable`/`unknown`).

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
