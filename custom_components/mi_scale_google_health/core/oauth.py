"""Google OAuth 2.0 primitives with no persisted credentials or browser handling."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .delivery import DeliveryFailure


AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
WRITE_SCOPE = "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.writeonly"
_EXPIRY_SKEW = timedelta(seconds=60)


def build_authorization_url(*, client_id: str, redirect_uri: str, state: str) -> str:
    """Build a server-side consent URL for the minimum normal-runtime scope."""
    return f"{AUTHORIZATION_URL}?{urlencode({
        'access_type': 'offline',
        'client_id': client_id,
        'prompt': 'consent',
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': WRITE_SCOPE,
        'state': state,
    })}"


@dataclass(slots=True)
class GoogleRefreshTokenProvider:
    """Obtain and cache an access token from a supplied refresh token in memory only."""

    client_id: str
    client_secret: str
    refresh_token: str
    opener: Callable[..., Any] = urlopen
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    timeout_seconds: float = 15.0
    _access_token: str | None = None
    _expires_at: datetime | None = None

    def access_token(self, *, force_refresh: bool = False) -> str:
        """Return a usable token, refreshing only when necessary or requested."""
        now = self.now()
        if (
            not force_refresh
            and self._access_token is not None
            and self._expires_at is not None
            and now + _EXPIRY_SKEW < self._expires_at
        ):
            return self._access_token

        request = Request(
            TOKEN_URL,
            data=urlencode(
                {
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token,
                }
            ).encode("ascii"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            response = self.opener(request, timeout=self.timeout_seconds)
        except HTTPError as error:
            try:
                category = "oauth_reauthorization_required" if error.code in (400, 401) else f"oauth_http_{error.code}"
                raise DeliveryFailure(category, status_code=error.code) from error
            finally:
                error.close()
        except URLError as error:
            raise DeliveryFailure("oauth_network_error") from error

        try:
            payload = json.loads(response.read().decode("utf-8"))
        except (AttributeError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DeliveryFailure("oauth_invalid_response", status_code=400) from error
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()

        try:
            token = payload["access_token"]
            expires_in = int(payload["expires_in"])
        except (KeyError, TypeError, ValueError) as error:
            raise DeliveryFailure("oauth_invalid_response", status_code=400) from error
        if not isinstance(token, str) or not token or expires_in <= 0:
            raise DeliveryFailure("oauth_invalid_response", status_code=400)
        self._access_token = token
        self._expires_at = now + timedelta(seconds=expires_in)
        return token
