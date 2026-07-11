"""OAuth2 configuration flow followed by local scale-entity selection."""

from __future__ import annotations

import logging
from typing import Any, Mapping

import voluptuous as vol

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector
from homeassistant.helpers import config_entry_oauth2_flow

from .const import CONF_BODY_FAT_ENTITY_ID, CONF_WEIGHT_ENTITY_ID, DOMAIN


_LOGGER = logging.getLogger(__name__)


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
