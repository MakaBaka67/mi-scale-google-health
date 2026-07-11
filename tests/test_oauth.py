from datetime import UTC, datetime
import json
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.oauth import (
    WRITE_SCOPE,
    GoogleRefreshTokenProvider,
    build_authorization_url,
)


class FakeTokenResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload
        self.closed = False

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def close(self) -> None:
        self.closed = True


class OAuthTests(unittest.TestCase):
    def test_authorization_url_requests_only_the_write_scope_and_csrf_state(self) -> None:
        url = build_authorization_url(
            client_id="test-client-id",
            redirect_uri="https://ha.example.test/auth/external/callback",
            state="test-csrf-state",
        )
        query = parse_qs(urlparse(url).query)
        self.assertEqual(query["scope"], [WRITE_SCOPE])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["state"], ["test-csrf-state"])
        self.assertEqual(query["response_type"], ["code"])

    def test_refreshes_once_then_uses_the_in_memory_token_cache(self) -> None:
        calls: list[object] = []
        response = FakeTokenResponse({"access_token": "synthetic-token", "expires_in": 3600})

        def opener(request: object, *, timeout: float) -> FakeTokenResponse:
            calls.extend([request, timeout])
            return response

        provider = GoogleRefreshTokenProvider(
            client_id="test-client-id",
            client_secret="test-client-secret",
            refresh_token="test-refresh-token",
            opener=opener,
            now=lambda: datetime(2026, 7, 11, tzinfo=UTC),
        )
        self.assertEqual(provider.access_token(), "synthetic-token")
        self.assertEqual(provider.access_token(), "synthetic-token")
        self.assertEqual(len(calls), 2)
        self.assertTrue(response.closed)

    def test_rejected_refresh_token_is_terminal_and_redacted(self) -> None:
        def rejected(*_args: object, **_kwargs: object) -> object:
            raise HTTPError("https://oauth2.googleapis.com/token", 400, "ignored", {}, None)

        provider = GoogleRefreshTokenProvider(
            client_id="test-client-id",
            client_secret="test-client-secret",
            refresh_token="test-refresh-token",
            opener=rejected,
        )
        with self.assertRaises(DeliveryFailure) as raised:
            provider.access_token()
        self.assertEqual(raised.exception.category, "oauth_reauthorization_required")
        self.assertEqual(raised.exception.status_code, 400)
