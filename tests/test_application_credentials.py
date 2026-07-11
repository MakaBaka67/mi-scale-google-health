import unittest

from homeassistant.core import HomeAssistant

from custom_components.mi_scale_google_health.application_credentials import (
    GoogleHealthAuthImplementation,
    async_get_auth_implementation,
    async_get_authorization_server,
)
from custom_components.mi_scale_google_health.core.oauth import (
    AUTHORIZATION_URL,
    TOKEN_URL,
    WRITE_SCOPE,
)
from homeassistant.components.application_credentials import ClientCredential


class ApplicationCredentialsTests(unittest.IsolatedAsyncioTestCase):
    async def test_declares_google_authorization_server_without_credentials(self) -> None:
        hass = HomeAssistant("/tmp/mi-scale-google-sync-test")
        server = await async_get_authorization_server(hass)
        self.assertEqual(server.authorize_url, AUTHORIZATION_URL)
        self.assertEqual(server.token_url, TOKEN_URL)

    async def test_requests_offline_write_only_access(self) -> None:
        hass = HomeAssistant("/tmp/mi-scale-google-sync-test")
        implementation = await async_get_auth_implementation(
            hass,
            "test",
            ClientCredential("client-id", "client-secret"),
        )
        self.assertIsInstance(implementation, GoogleHealthAuthImplementation)
        self.assertEqual(
            implementation.extra_authorize_data,
            {
                "access_type": "offline",
                "prompt": "consent",
                "scope": WRITE_SCOPE,
            },
        )
