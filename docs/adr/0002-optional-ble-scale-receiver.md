# ADR 0002: Optional Passive Mi Scale 2 (0x181B) BLE Receiver and Restart Hardening

## Status

Accepted (v0.3.0).

## Context

On Mi Body Composition Scale 2 (`0x181B`, XMTZC02HM/XMTZC05HM/NUN4049CN), the
pre-step-off advertisement (`mass_stabilized=True`, `impedance_stabilized=True`,
`mass_removed=False`) is broadcast only briefly before the user steps off, after
which the scale repeats the finalized measurement with `mass_removed=True` and a
frozen 7-byte internal RTC timestamp for several minutes. Under passive scanning
with packet loss, upstream `xiaomi_ble` discards every `mass_removed=True` frame,
so finalized weight and impedance never reach BodyMiScale or Google Health.

Separately, during Home Assistant restarts and BodyMiScale reloads, restored
source sensors write their previous numeric values (`old_state` missing or
`unavailable`), which could otherwise look like a fresh weighing.

## Decision

1. Add an opt-in, isolated passive BLE receiver (`core/ble_scale.py`,
   `ble_receiver.py`, `sensor.py`, `binary_sensor.py`) configured via the
   integration's `OptionsFlow` and disabled by default.
2. Use `after_dependencies: ["bluetooth"]` with zero third-party runtime
   requirements so non-Bluetooth installations remain unaffected.
3. Recover finalized `mass_removed=True` advertisements once per measurement
   using session state and the scale's 7-byte RTC timestamp, persisting only the
   last RTC tuple in Home Assistant private `.storage` (no health measurements)
   so post-restart stale replays stay suppressed while genuinely newer readings
   are recovered.
4. Harden `MeasurementBridge` to ignore events while `hass.state != CoreState.running`,
   ignore `state_changed` restorations from `None` or `unavailable`, and require
   live body-fat observation before accepting a snapshot correlation.

## Consequences

- Users who want standard entity-only operation see no behavior or dependency
  change.
- Users affected by dropped pre-step-off `0x181B` packets can enable the passive
  receiver from the UI, point BodyMiScale at its entities, and keep full
  BodyMiScale metrics without patching Home Assistant Core or waiting for
  upstream dependency bumps.
- Restarts and integration reloads no longer risk queuing phantom cloud
  measurements.
