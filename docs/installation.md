# Installation

## HACS Custom Repository

1. In Home Assistant, open HACS > Integrations.
2. Open the three-dot menu and choose **Custom repositories**.
3. Add `https://github.com/olmedocr/mi-scale-google-health` as an
   **Integration** repository.
4. Install **Mi Scale Google Health** release `v0.2.0` or newer.
5. Restart Home Assistant when HACS requests it.
6. Configure or reauthorize the integration in Settings > Devices & services.

## Migration from Local v0.1.x

Create a Home Assistant backup first. Do not remove the existing config entry:
it contains the selected sensors and Home Assistant-managed OAuth data.

1. Rename the local component directory as a rollback copy.
2. Install the HACS release without restarting between those two actions.
3. Restart Home Assistant and complete reauthorization to grant the read scope.
4. Perform one normal weighing and confirm both verified points in Google
   Health.
5. Remove the rollback copy only after that end-to-end test succeeds.

The queue schema migrates in place. Unsent v0.1.x values are preserved;
already-sent v0.1.x values are compacted to short-lived HMAC fingerprints.
