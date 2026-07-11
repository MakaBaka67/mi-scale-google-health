from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest

from custom_components.mi_scale_google_health.core.oauth_store import (
    OAuthCredentials,
    OAuthSecretStore,
)


NOW = datetime(2026, 7, 11, 12, 0, tzinfo=UTC)


class OAuthSecretStoreTests(unittest.TestCase):
    def test_persists_synthetic_credentials_with_restrictive_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "storage" / "oauth.json"
            store = OAuthSecretStore(path, state_factory=lambda: "test-state")
            credentials = OAuthCredentials(
                client_id="test-client-id",
                client_secret="test-client-secret",
                redirect_uri="https://ha.example.test/auth/external/callback",
                refresh_token="test-refresh-token",
            )
            store.save_credentials(credentials)

            self.assertEqual(store.load_credentials(), credentials)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)

    def test_authorization_state_is_persistent_expiring_and_single_use(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            store = OAuthSecretStore(Path(temp_dir) / "oauth.json", state_factory=lambda: "test-state")
            session = store.begin_authorization(now=NOW, lifetime=timedelta(minutes=5))
            self.assertEqual(session.state, "test-state")
            self.assertTrue(store.consume_authorization_state(state="test-state", now=NOW))
            self.assertFalse(store.consume_authorization_state(state="test-state", now=NOW))

            store.begin_authorization(now=NOW, lifetime=timedelta(minutes=5))
            self.assertFalse(store.consume_authorization_state(state="wrong-state", now=NOW))
            store.begin_authorization(now=NOW, lifetime=timedelta(minutes=5))
            self.assertFalse(store.consume_authorization_state(state="test-state", now=NOW + timedelta(minutes=6)))
