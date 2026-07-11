"""Google Health transport backed by Home Assistant's OAuth2 session."""

from __future__ import annotations

import logging
from typing import Protocol

from aiohttp import ClientError

from homeassistant.exceptions import OAuth2TokenRequestReauthError, OAuth2TokenRequestTransientError

from .core.delivery import DeliveryFailure
from .core.domain import DeliveryPoint
from .core.google_health import point_body, point_url


_LOGGER = logging.getLogger(__name__)


class HomeAssistantOAuthSession(Protocol):
    @property
    def valid_token(self) -> bool: ...

    async def async_ensure_token_valid(self) -> None: ...

    async def async_request(self, method: str, url: str, **kwargs: object) -> object: ...


class HomeAssistantGoogleHealthTransport:
    """Use Home Assistant to refresh tokens and perform the authenticated HTTPS request."""

    def __init__(self, session: HomeAssistantOAuthSession) -> None:
        self._session = session

    async def async_send(self, point: DeliveryPoint) -> None:
        token_was_valid = self._session.valid_token
        try:
            _LOGGER.debug("OAuth token validity check started before metric=%s delivery", point.metric)
            await self._session.async_ensure_token_valid()
            if token_was_valid:
                _LOGGER.debug("OAuth token was valid; no refresh was needed")
            else:
                _LOGGER.debug("OAuth token refresh completed before delivery")
            _LOGGER.debug("Google Health request started for metric=%s", point.metric)
            response = await self._session.async_request(
                "POST", point_url(point), json=point_body(point)
            )
        except OAuth2TokenRequestReauthError as error:
            _LOGGER.debug("OAuth token check or request requires reauthorization")
            raise DeliveryFailure("oauth_reauthorization_required", status_code=401) from error
        except OAuth2TokenRequestTransientError as error:
            _LOGGER.debug("OAuth token check or request failed transiently")
            raise DeliveryFailure("oauth_transient_error") from error
        except ClientError as error:
            _LOGGER.debug("Google Health request failed with a network client error")
            raise DeliveryFailure("network_error") from error

        try:
            status = response.status
            _LOGGER.debug("Google Health request completed with HTTP status=%d", status)
            if status == 409:
                _LOGGER.debug("Google Health point already exists; accepting idempotent delivery")
                return
            if status >= 400:
                retry_after = _retry_after(response.headers.get("Retry-After"))
                category = "oauth_reauthorization_required" if status == 401 else f"http_{status}"
                _LOGGER.debug(
                    "Google Health request rejected: category=%s retry_after_present=%s",
                    category,
                    retry_after is not None,
                )
                raise DeliveryFailure(category, status_code=status, retry_after=retry_after)
        finally:
            response.release()


def _retry_after(value: str | None) -> int | None:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None
