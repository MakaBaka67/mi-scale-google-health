"""Google Health transport backed by Home Assistant's OAuth2 session."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol

from aiohttp import ClientError
from homeassistant.exceptions import OAuth2TokenRequestReauthError, OAuth2TokenRequestTransientError

from .core.delivery import DeliveryFailure
from .core.domain import DeliveryPoint
from .core.google_health import point_body, point_collection_url, point_resource_url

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

    async def async_create(self, point: DeliveryPoint) -> bool:
        """Create the point and report whether Google completed its operation."""
        try:
            await self._async_ensure_token(point)
            _LOGGER.debug("Google Health request started for metric=%s", point.metric)
            response = await self._session.async_request(
                "POST", point_collection_url(point), json=point_body(point)
            )
        except Exception as error:
            raise self._delivery_failure(error) from error

        try:
            status = response.status
            _LOGGER.debug("Google Health request completed with HTTP status=%d", status)
            if status == 409:
                _LOGGER.debug("Google Health point conflict requires read verification")
                return False
            if status >= 400:
                retry_after = _retry_after(response.headers.get("Retry-After"))
                category = "oauth_reauthorization_required" if status == 401 else f"http_{status}"
                raise DeliveryFailure(category, status_code=status, retry_after=retry_after)
            operation = await response.json(content_type=None)
            if not isinstance(operation, dict) or "done" not in operation:
                raise DeliveryFailure("operation_invalid", status_code=400)
            if operation["done"] is True and "error" in operation:
                raise DeliveryFailure("operation_error", status_code=400)
            if not isinstance(operation["done"], bool):
                raise DeliveryFailure("operation_invalid", status_code=400)
            if operation["done"] is False:
                _LOGGER.debug("Google Health create operation remains pending")
                raise DeliveryFailure("verification_not_ready")
            _LOGGER.debug("Google Health create operation accepted for metric=%s", point.metric)
            return True
        finally:
            response.release()

    async def async_verify(self, point: DeliveryPoint) -> None:
        """Read back and compare the point before the queue marks it as delivered."""
        try:
            await self._async_ensure_token(point)
            response = await self._session.async_request("GET", point_resource_url(point))
        except Exception as error:
            raise self._delivery_failure(error) from error

        try:
            status = response.status
            _LOGGER.debug("Google Health verification completed with HTTP status=%d", status)
            if status == 404:
                raise DeliveryFailure("verification_not_ready")
            if status == 403:
                raise DeliveryFailure("verification_forbidden", status_code=status)
            if status >= 400:
                retry_after = _retry_after(response.headers.get("Retry-After"))
                category = "oauth_reauthorization_required" if status == 401 else f"http_{status}"
                raise DeliveryFailure(category, status_code=status, retry_after=retry_after)
            payload = await response.json(content_type=None)
            if not _matches_point(payload, point):
                raise DeliveryFailure("verification_mismatch", status_code=400)
            _LOGGER.debug("Google Health point verified for metric=%s", point.metric)
        finally:
            response.release()

    async def _async_ensure_token(self, point: DeliveryPoint) -> None:
        token_was_valid = self._session.valid_token
        _LOGGER.debug("OAuth token validity check started before metric=%s request", point.metric)
        await self._session.async_ensure_token_valid()
        if token_was_valid:
            _LOGGER.debug("OAuth token was valid; no refresh was needed")
        else:
            _LOGGER.debug("OAuth token refresh completed before request")

    @staticmethod
    def _delivery_failure(error: Exception) -> DeliveryFailure:
        if isinstance(error, DeliveryFailure):
            return error
        if isinstance(error, OAuth2TokenRequestReauthError):
            _LOGGER.debug("OAuth token check or request requires reauthorization")
            return DeliveryFailure("oauth_reauthorization_required", status_code=401)
        if isinstance(error, OAuth2TokenRequestTransientError):
            _LOGGER.debug("OAuth token check or request failed transiently")
            return DeliveryFailure("oauth_transient_error")
        if isinstance(error, ClientError):
            _LOGGER.debug("Google Health request failed with a network client error")
            return DeliveryFailure("network_error")
        raise error


def _retry_after(value: str | None) -> int | None:
    try:
        seconds = int(value)
    except TypeError, ValueError:
        return None
    return seconds if seconds > 0 else None


def _matches_point(payload: object, point: DeliveryPoint) -> bool:
    if not isinstance(payload, dict):
        return False
    name = payload.get("name")
    if not isinstance(name, str) or name.rsplit("/", 1)[-1] != point.point_id:
        return False
    metric_key = "weight" if point.metric == "weight" else "bodyFat"
    metric = payload.get(metric_key)
    if not isinstance(metric, dict):
        return False
    sample_time = metric.get("sampleTime")
    if not isinstance(sample_time, dict) or not _matches_sample_time(sample_time, point):
        return False
    value_key = "weightGrams" if point.metric == "weight" else "percentage"
    expected = point.value * Decimal("1000") if point.metric == "weight" else point.value
    return _decimal_equals(metric.get(value_key), expected)


def _matches_sample_time(sample_time: dict[object, object], point: DeliveryPoint) -> bool:
    physical_time = sample_time.get("physicalTime")
    utc_offset = sample_time.get("utcOffset")
    if not isinstance(physical_time, str) or utc_offset != f"{point.utc_offset_seconds}s":
        return False
    try:
        observed_at = datetime.fromisoformat(physical_time.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return False
    return observed_at == point.measured_at.astimezone(UTC)


def _decimal_equals(value: object, expected: Decimal) -> bool:
    try:
        return Decimal(str(value)) == expected
    except InvalidOperation, ValueError:
        return False
