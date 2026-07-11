# Installation

## HACS Custom Repository

1. In Home Assistant, open HACS.
2. Open the integrations section and choose the three-dot menu.
3. Choose **Custom repositories**.
4. Add `https://github.com/olmedocr/mi-scale-google-health` with category
   **Integration**.
5. Search for **Mi Scale Google Health**, install the latest release, and
   restart Home Assistant when HACS requests it.
6. Add **Mi Scale Google Health** from Settings > Devices & services.

HACS custom-repository installation does not grant this integration access to
your Google account. OAuth authorization occurs later, inside Home Assistant.

## Removal and Rollback

Before upgrading or removing the integration, create a Home Assistant backup.
To stop delivery, disable or remove the integration's config entry first. This
does not delete Home Assistant history or existing Google Health data.

To roll back, install a prior HACS release, restart Home Assistant, and inspect
the redacted integration logs. Do not delete the integration storage unless you
intend to discard unsent queue items.
