# Configuration

## Prerequisites

- Home Assistant with a working Xiaomi BLE and Bodymiscale setup, or equivalent
  entities that provide stable weight and body-fat percentage.
- A Google Cloud OAuth client configured through Home Assistant Application
  Credentials. The integration asks only for the Google Health measurement
  write scope.
- An existing secure Home Assistant URL suitable for the OAuth redirect. Do not
  open a new public port or disable TLS to configure this integration.

## Setup

1. Add the integration in Settings > Devices & services.
2. Enter the OAuth client credentials in Home Assistant's Application
   Credentials dialog. They remain managed by Home Assistant and must never be
   copied into YAML, Git, or logs.
3. Complete Google's consent screen once.
4. Select the weight entity and the body-fat entity that belong to the same
   scale and person.

The integration waits for a new body-fat value after a weight event. A
measurement missing body fat is retained by the source integration but is not
uploaded. A subsequent body-fat event older than the pending weight is not
combined with it.

## Delivery Behavior

- Measurements are queued durably before network delivery.
- Duplicate fingerprints inside the same 30-second window are intentionally
  suppressed for a one-person setup.
- Two distinct complete measurements more than 30 seconds apart are delivered
  independently.
- Temporary network and rate-limit failures use exponential backoff. OAuth
  failures trigger Home Assistant reauthentication instead of retrying forever.
- The original capture instant and UTC offset are sent to Google Health, so
  summer and winter time are represented correctly.
