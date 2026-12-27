# Configuration

## Prerequisites

- Home Assistant source sensors that provide fresh weight and body-fat
  percentage for the same scale measurement.
- A Google Cloud OAuth web client entered through Home Assistant Application
  Credentials.
- An existing secure Home Assistant URL suitable for Google's OAuth redirect.
  Do not expose a new service or weaken TLS for this integration.

## Setup

1. Add **Mi Scale Google Health** in Settings > Devices & services.
2. Enter the OAuth client ID and secret in the Application Credentials dialog.
3. Complete Google consent for health-metrics read and write access.
4. Select the weight and body-fat sensors from the same scale and person.

The integration uploads only complete measurements. Weight and body-fat source
reports may arrive in either order, but must be observed within 30 seconds of
each other. Home Assistant reports whose value is unchanged are also observed,
so two consecutive weighings can legitimately produce the same rounded value.
Startup and integration-reload restorations (`old_state` missing or
`unavailable`, or events emitted before Home Assistant finishes starting) are
ignored so restored states never create phantom cloud uploads.

## Optional Passive Mi Scale 2 (`0x181B`) BLE Receiver

If `xiaomi_ble` drops finalized Mi Body Composition Scale 2 weigh-ins when the
short pre-step-off packet is missed over Bluetooth, you can enable the optional
passive BLE receiver in **Settings > Devices & services > Mi Scale Google
Health > Configure**:

1. Enable **Enable passive Mi Scale 2 (0x181B) BLE receiver**.
2. Select a discovered scale or enter its Bluetooth MAC address
   (`AA:BB:CC:DD:EE:FF`).
3. Save. The integration reloads and exposes **Mass**, **Impedance**,
   **Stabilized**, and diagnostic **Mass non-stabilized** entities under a
   **Mi Scale 2 BLE Receiver** device.
4. Point BodyMiScale's weight, impedance, and stabilized sensors to those
   entities. Leave **Mi Scale Google Health** pointing to BodyMiScale's weight
   and body-fat entities.

Disabling the option and saving cleanly unregisters the passive Bluetooth
callback.

## Reauthorization

The integration requests the Google Health read scope to verify writes by
readback. When Google confirms a create operation but denies that readback with
`HTTP 403`, the completed operation is accepted as the delivery confirmation;
reauthorization is not started solely for that response. Existing v0.1.x
entries must complete Home Assistant reauthorization once after upgrading.
Queued measurements remain local while authorization is renewed and are
resumed automatically after successful reauthorization.
