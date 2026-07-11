# Runtime Debugging

Enable debug logging only for `custom_components.mi_scale_google_health` during
a controlled normal weighing. Logs report listener order, queue state,
operation category, verification state, retry delay, and reauthorization.

Logs must not contain measurements, timestamps, entity IDs, point IDs, OAuth
codes, tokens, credentials, headers, or request/response bodies.

A successful delivery has this redacted sequence:

1. measurement accepted by the persistent queue;
2. create request accepted or conflict observed;
3. named point verified by readback;
4. both points complete and measurement values purged.

`verification_not_ready` is retryable. `oauth_reauthorization_required` keeps
the queue item in `reauth_pending` until Home Assistant completes the standard
reauthorization flow.
