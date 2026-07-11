"""Describe Google Health OAuth for Home Assistant Application Credentials."""

from homeassistant.components.application_credentials import (
    AuthImplementation,
    AuthorizationServer,
    ClientCredential,
)
from homeassistant.core import HomeAssistant

from .core.oauth import AUTHORIZATION_URL, TOKEN_URL, WRITE_SCOPE


AUTHORIZATION_SERVER = AuthorizationServer(
    authorize_url=AUTHORIZATION_URL,
    token_url=TOKEN_URL,
)


class GoogleHealthAuthImplementation(AuthImplementation):
    """Request the minimum Google Health write access through Home Assistant."""

    @property
    def extra_authorize_data(self) -> dict[str, str]:
        """Request offline, write-only access for the recurring server-side flow."""
        return {
            "access_type": "offline",
            "prompt": "consent",
            "scope": WRITE_SCOPE,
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
