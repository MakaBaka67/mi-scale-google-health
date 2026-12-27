"""Constants for the Mi Scale Google Health integration."""

from typing import Final

DOMAIN: Final = "mi_scale_google_health"
CONF_WEIGHT_ENTITY_ID: Final = "weight_entity_id"
CONF_BODY_FAT_ENTITY_ID: Final = "body_fat_entity_id"
CONF_BLE_ENABLED: Final = "ble_enabled"
CONF_BLE_SCALE_ADDRESS: Final = "ble_scale_address"
STORAGE_PREFIX: Final = f"{DOMAIN}."
BLE_STORAGE_VERSION: Final = 1
BLE_STABILIZED_AUTO_RESET_SECONDS: Final = 15

AUTHORIZATION_URL: Final = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL: Final = "https://oauth2.googleapis.com/token"
WRITE_SCOPE: Final = (
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.writeonly"
)
READ_SCOPE: Final = (
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly"
)
OAUTH_SCOPES: Final = f"{WRITE_SCOPE} {READ_SCOPE}"
