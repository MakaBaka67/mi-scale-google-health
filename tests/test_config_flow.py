import unittest
from types import MappingProxyType
from unittest.mock import PropertyMock, patch

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.config_entry_oauth2_flow import (
    AbstractOAuth2Implementation,
    async_get_implementations,
    async_register_implementation,
)

from custom_components.mi_scale_google_health.config_flow import (
    MiScaleGoogleHealthConfigFlow,
    MiScaleGoogleHealthOptionsFlow,
)
from custom_components.mi_scale_google_health.const import (
    CONF_BLE_ENABLED,
    CONF_BLE_SCALE_ADDRESS,
    DOMAIN,
)


class FakeOAuthImplementation(AbstractOAuth2Implementation):
    name = "Synthetic Application Credentials"
    domain = "synthetic_application_credentials"

    def __init__(self) -> None:
        self.resolved_data: dict | None = None

    async def async_generate_authorize_url(self, flow_id: str) -> str:
        return f"https://oauth.example.test/authorize?flow_id={flow_id}"

    async def async_resolve_external_data(self, external_data: dict) -> dict:
        self.resolved_data = external_data
        return {"access_token": "synthetic-token", "expires_in": 3600}

    async def _async_refresh_token(self, _token: dict) -> dict:
        return {"access_token": "synthetic-token", "expires_in": 3600}


class ConfigFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_oauth_completion_advances_to_source_selection(self) -> None:
        flow = MiScaleGoogleHealthConfigFlow()
        oauth_data = {
            "auth_implementation": "application_credentials",
            "token": {"access_token": "synthetic-token", "expires_at": 0},
        }

        result = await flow.async_oauth_create_entry(oauth_data)

        self.assertEqual(result["type"], FlowResultType.FORM)
        self.assertEqual(result["step_id"], "sources")
        self.assertEqual(flow._oauth_data, oauth_data)

    async def test_registered_implementation_handles_simulated_callback_data(self) -> None:
        hass = HomeAssistant("/tmp/mi-scale-google-sync-oauth-flow")
        implementation = FakeOAuthImplementation()
        async_register_implementation(hass, DOMAIN, implementation)
        self.assertEqual(
            await async_get_implementations(hass, DOMAIN), {implementation.domain: implementation}
        )

        flow = MiScaleGoogleHealthConfigFlow()
        flow.hass = hass
        flow.flow_id = "synthetic-flow"
        external_step = await flow.async_step_pick_implementation(
            {"implementation": implementation.domain}
        )
        self.assertEqual(external_step["type"], FlowResultType.EXTERNAL_STEP)

        callback_done = await flow.async_step_auth(
            {"state": {"flow_id": "synthetic-flow"}, "code": "synthetic-code"}
        )
        self.assertEqual(callback_done["type"], FlowResultType.EXTERNAL_STEP_DONE)

        sources_form = await flow.async_step_creation()
        self.assertEqual(sources_form["type"], FlowResultType.FORM)
        self.assertEqual(sources_form["step_id"], "sources")
        self.assertEqual(
            implementation.resolved_data,
            {"state": {"flow_id": "synthetic-flow"}, "code": "synthetic-code"},
        )

    async def test_options_flow_validates_and_normalizes_ble_address(self) -> None:
        entry = ConfigEntry(
            data={},
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            entry_id="synthetic-entry",
            minor_version=1,
            options={},
            pref_disable_new_entities=False,
            pref_disable_polling=False,
            source=SOURCE_USER,
            subentries_data=None,
            title="Synthetic",
            unique_id="synthetic-unique",
            version=1,
        )
        flow = MiScaleGoogleHealthOptionsFlow()
        with patch.object(
            MiScaleGoogleHealthOptionsFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=entry,
        ):
            missing = await flow.async_step_init(
                {CONF_BLE_ENABLED: True, CONF_BLE_SCALE_ADDRESS: ""}
            )
            self.assertEqual(missing["type"], FlowResultType.FORM)
            self.assertEqual(missing["errors"], {CONF_BLE_SCALE_ADDRESS: "ble_address_required"})

            invalid = await flow.async_step_init(
                {CONF_BLE_ENABLED: True, CONF_BLE_SCALE_ADDRESS: "invalid-mac"}
            )
            self.assertEqual(invalid["type"], FlowResultType.FORM)
            self.assertEqual(invalid["errors"], {CONF_BLE_SCALE_ADDRESS: "invalid_ble_address"})

            valid = await flow.async_step_init(
                {CONF_BLE_ENABLED: True, CONF_BLE_SCALE_ADDRESS: "aa-bb-cc-dd-ee-ff"}
            )
            self.assertEqual(valid["type"], FlowResultType.CREATE_ENTRY)
            self.assertEqual(
                valid["data"],
                {CONF_BLE_ENABLED: True, CONF_BLE_SCALE_ADDRESS: "AA:BB:CC:DD:EE:FF"},
            )

            disabled = await flow.async_step_init(
                {CONF_BLE_ENABLED: False, CONF_BLE_SCALE_ADDRESS: ""}
            )
            self.assertEqual(disabled["type"], FlowResultType.CREATE_ENTRY)
            self.assertEqual(
                disabled["data"],
                {CONF_BLE_ENABLED: False, CONF_BLE_SCALE_ADDRESS: ""},
            )
