"""Describe Google Health OAuth for Home Assistant Application Credentials."""

from homeassistant.components.application_credentials import (
    AuthImplementation,
    AuthorizationServer,
    ClientCredential,
)
from homeassistant.core import HomeAssistant

from .const import AUTHORIZATION_URL, OAUTH_SCOPES, TOKEN_URL

AUTHORIZATION_SERVER = AuthorizationServer(
    authorize_url=AUTHORIZATION_URL,
    token_url=TOKEN_URL,
)


class GoogleHealthAuthImplementation(AuthImplementation):
    """Request the minimum Google Health access needed for verified delivery."""

    @property
    def extra_authorize_data(self) -> dict[str, str]:
        """Request offline read/write access for the recurring server-side flow."""
        return {
            "access_type": "offline",
            "prompt": "consent",
            "scope": OAUTH_SCOPES,
        }


async def async_get_authorization_server(hass: HomeAssistant) -> AuthorizationServer:
    """Return the official Google OAuth endpoints without handling secrets locally."""
    return AUTHORIZATION_SERVER


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> GoogleHealthAuthImplementation:
    """Return the scoped OAuth implementation owned by Application Credentials."""
    return GoogleHealthAuthImplementation(
        hass,
        auth_domain,
        credential,
        AUTHORIZATION_SERVER,
    )
