# ADR 0001: Verified Google Health Delivery

## Status

Accepted, 2026-07-11.

## Context

Google Health creates data points asynchronously and returns an Operation.
An HTTP success status proves that the request was accepted, not that the
deterministic data point is available with the intended measurement data.

## Decision

The integration requests both the Google Health measurement write and readonly
scopes. A queue point is marked sent only after a named `GET` confirms its
identifier, metric value, original physical timestamp, and UTC offset.

An incomplete Operation and a temporary `404` move the point to
`verification_pending` with bounded retry. A `409` is never accepted directly;
it follows the same readback verification. OAuth `401` responses preserve the
point in `reauth_pending` until Home Assistant reauthorization reloads the
entry.

## Consequences

Existing v0.1.x entries need one reauthorization to grant the readonly scope.
The queue retains measurements until both points are verified, then removes the
values and keeps only their HMAC fingerprint for 90 seconds.
