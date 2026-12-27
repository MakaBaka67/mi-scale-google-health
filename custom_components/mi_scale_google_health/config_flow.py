"""OAuth2 configuration flow, local source selection, and optional BLE options."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_entry_oauth2_flow, selector

from .const import (
    CONF_BLE_ENABLED,
    CONF_BLE_SCALE_ADDRESS,
    CONF_BODY_FAT_ENTITY_ID,
    CONF_WEIGHT_ENTITY_ID,
    DOMAIN,
)
from .core.ble_scale import SERVICE_SCALE2_UUID, normalize_ble_address

_LOGGER = logging.getLogger(__name__)


def _discover_scale2_address_options(
    hass: HomeAssistant | None,
) -> list[selector.SelectOptionDict]:
    """Return currently visible 0x181B Mi Scale 2 addresses without active scanning."""
    if hass is None:
        return []
    try:
        from homeassistant.components import bluetooth

        discovered = bluetooth.async_discovered_service_info(hass, connectable=False)
    except Exception:
        return []

    options: list[selector.SelectOptionDict] = []
    seen: set[str] = set()
    for info in discovered:
        service_data = getattr(info, "service_data", None)
        if not isinstance(service_data, dict) or SERVICE_SCALE2_UUID not in service_data:
            continue
        raw_address = getattr(info, "address", "")
        try:
            normalized = normalize_ble_address(str(raw_address))
        except ValueError:
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        name = getattr(info, "name", None) or "Mi Scale 2"
        options.append(selector.SelectOptionDict(value=normalized, label=f"{name} ({normalized})"))
    return options


class MiScaleGoogleHealthConfigFlow(
    config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN
):
    """Authorize with Home Assistant, then choose the local scale sources."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        """Initialize the OAuth flow state without retaining raw credentials ourselves."""
        super().__init__()
        self._oauth_data: dict[str, Any] | None = None
        self._reauth_entry = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow for optional passive BLE scale reception."""
        del config_entry
        return MiScaleGoogleHealthOptionsFlow()

    @property
    def logger(self):
        """Return the OAuth helper logger."""
        return logging.getLogger(__name__)

    async def async_oauth_create_entry(self, data: dict) -> ConfigFlowResult:
        """Keep Home Assistant-managed OAuth data until source selection completes."""
        if self._reauth_entry is not None:
            _LOGGER.debug("OAuth reauthentication completed; reloading existing entry")
            return self.async_update_reload_and_abort(
                self._reauth_entry,
                data={**self._reauth_entry.data, **data},
            )
        _LOGGER.debug("OAuth authorization completed; requesting local source selection")
        self._oauth_data = data
        return await self.async_step_sources()

    async def async_step_reauth(self, _entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start OAuth reauthentication without asking again for source entities."""
        _LOGGER.debug("OAuth reauthentication flow started")
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm before redirecting the user to the OAuth provider."""
        if user_input is None:
            _LOGGER.debug("OAuth reauthentication is awaiting user confirmation")
            return self.async_show_form(step_id="reauth_confirm", data_schema=vol.Schema({}))
        _LOGGER.debug("OAuth reauthentication confirmed; redirecting to provider")
        return await self.async_step_pick_implementation()

    async def async_step_sources(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            _LOGGER.debug("Local source selection submitted")
            await self.async_set_unique_id(
                f"{user_input[CONF_WEIGHT_ENTITY_ID]}:{user_input[CONF_BODY_FAT_ENTITY_ID]}"
            )
            self._abort_if_unique_id_configured()
            assert self._oauth_data is not None
            return self.async_create_entry(
                title="Mi Scale Google Health", data={**self._oauth_data, **user_input}
            )

        _LOGGER.debug("Local source selection form displayed")
        return self.async_show_form(
            step_id="sources",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_WEIGHT_ENTITY_ID): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Required(CONF_BODY_FAT_ENTITY_ID): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="sensor")
                    ),
                }
            ),
        )


class MiScaleGoogleHealthOptionsFlow(OptionsFlow):
    """Configure the optional passive Mi Scale 2 (0x181B) BLE receiver."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current_enabled = bool(self.config_entry.options.get(CONF_BLE_ENABLED, False))
        current_address = str(self.config_entry.options.get(CONF_BLE_SCALE_ADDRESS, ""))

        if user_input is not None:
            ble_enabled = bool(user_input.get(CONF_BLE_ENABLED, False))
            raw_address = str(user_input.get(CONF_BLE_SCALE_ADDRESS, "")).strip()
            normalized_address = ""

            if ble_enabled:
                if not raw_address:
                    errors[CONF_BLE_SCALE_ADDRESS] = "ble_address_required"
                else:
                    try:
                        normalized_address = normalize_ble_address(raw_address)
                    except ValueError:
                        errors[CONF_BLE_SCALE_ADDRESS] = "invalid_ble_address"
            elif raw_address:
                try:
                    normalized_address = normalize_ble_address(raw_address)
                except ValueError:
                    normalized_address = ""

            if not errors:
                _LOGGER.debug(
                    "Options updated: ble_enabled=%s has_ble_address=%s",
                    ble_enabled,
                    bool(normalized_address),
                )
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_BLE_ENABLED: ble_enabled,
                        CONF_BLE_SCALE_ADDRESS: normalized_address,
                    },
                )
            current_enabled = ble_enabled
            current_address = raw_address

        discovered_options = _discover_scale2_address_options(getattr(self, "hass", None))
        if discovered_options:
            address_selector: Any = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=discovered_options,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
        else:
            address_selector = selector.TextSelector()

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_BLE_ENABLED, default=current_enabled
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_BLE_SCALE_ADDRESS, default=current_address
                    ): address_selector,
                }
            ),
            errors=errors,
        )
