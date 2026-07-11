# Runtime Debugging

## Scope

Version `0.1.5` emits `DEBUG` records only under
`custom_components.mi_scale_google_health`. It is intended for a short,
controlled diagnostic run after a normal weighing.

The records show, without measurement contents:

- integration setup and listener registration;
- OAuth configuration, token-validity checks, and successful refresh checks;
- weight/body-fat event order and correlation decisions;
- queue acceptance or deduplication;
- delivery-cycle counts, metric type, retry category, and retry delay;
- HTTP status category and reauthentication requests.

## Explicit Redaction Boundary

The integration must not log weight, body-fat percentage, timestamps, tokens,
OAuth codes, credentials, entity identifiers, point identifiers, request or
response bodies, or HTTP headers. A local regression test asserts that the
diagnostic paths do not emit synthetic measurement or point data.

## Evidence To Collect

Enable debug logging for the integration only, restart or reload it, then carry
out one ordinary weighing with no manual service calls. Record only the
redacted message sequence and these outcomes:

1. setup completed and both listeners registered;
2. order of the weight and body-fat callbacks;
3. correlation result;
4. queue accepted, deduplicated, or rejected;
5. delivery outcome, retry category, or reauthentication signal;
6. final persistent queue state by metric and state count only.

Do not paste full system logs, OAuth callback URLs, or configuration exports
into this repository or discussion.

## Delivery Semantics

New Google Health points are created through the collection `POST` endpoint.
The integration uses deterministic, opaque point IDs and treats a `409` as an
idempotent success after an ambiguous prior create request. An unpaired weight
expires after 30 seconds, and the queue stores the UTC offset at the original
measurement instant so daylight-saving transitions remain correct.
