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
            _LOGGER.debug(
                "Google Health request started for metric=%s: operation=create method=POST",
                point.metric,
            )
            response = await self._session.async_request(
                "POST", point_collection_url(point), json=point_body(point)
            )
        except Exception as error:
            try:
                failure = self._delivery_failure(error)
            except Exception:
                _LOGGER.debug(
                    "Google Health create request raised an unexpected error: error_type=%s",
                    type(error).__name__,
                )
                raise
            _LOGGER.debug(
                "Google Health create request failed before a response: category=%s error_type=%s",
                failure.category,
                type(error).__name__,
            )
            raise failure from error

        try:
            status = response.status
            _LOGGER.debug(
                "Google Health request completed with HTTP status=%d: operation=create "
                "metric=%s status_class=%s",
                status,
                point.metric,
                _status_class(status),
            )
            if status == 409:
                _LOGGER.debug(
                    "Google Health point conflict requires read verification: "
                    "metric=%s category=conflict",
                    point.metric,
                )
                return False
            if status >= 400:
                retry_after_header = response.headers.get("Retry-After")
                retry_after = _retry_after(retry_after_header)
                category = "oauth_reauthorization_required" if status == 401 else f"http_{status}"
                _LOGGER.debug(
                    "Google Health create response rejected: metric=%s category=%s "
                    "retry_after_present=%s retry_after_valid=%s",
                    point.metric,
                    category,
                    retry_after_header is not None,
                    retry_after is not None,
                )
                raise DeliveryFailure(category, status_code=status, retry_after=retry_after)
            try:
                operation = await response.json(content_type=None)
            except Exception as error:
                _LOGGER.debug(
                    "Google Health create response could not be decoded: metric=%s "
                    "error_type=%s",
                    point.metric,
                    type(error).__name__,
                )
                raise
            if not isinstance(operation, dict) or "done" not in operation:
                _LOGGER.debug(
                    "Google Health create operation invalid: metric=%s "
                    "operation_object=%s done_present=%s",
                    point.metric,
                    isinstance(operation, dict),
                    isinstance(operation, dict) and "done" in operation,
                )
                raise DeliveryFailure("operation_invalid", status_code=400)
            done = operation["done"]
            _LOGGER.debug(
                "Google Health create operation inspected: metric=%s done_type=%s "
                "done_value=%s error_present=%s",
                point.metric,
                type(done).__name__,
                _boolean_marker(done),
                "error" in operation,
            )
            if operation["done"] is True and "error" in operation:
                _LOGGER.debug(
                    "Google Health create operation failed: metric=%s category=operation_error",
                    point.metric,
                )
                raise DeliveryFailure("operation_error", status_code=400)
            if not isinstance(operation["done"], bool):
                _LOGGER.debug(
                    "Google Health create operation invalid: metric=%s category=done_not_boolean",
                    point.metric,
                )
                raise DeliveryFailure("operation_invalid", status_code=400)
            if operation["done"] is False:
                _LOGGER.debug(
                    "Google Health create operation remains pending: metric=%s "
                    "next_step=verification_retry",
                    point.metric,
                )
                raise DeliveryFailure("verification_not_ready")
            _LOGGER.debug(
                "Google Health create operation accepted for metric=%s: "
                "completion=confirmed confirmation=authoritative",
                point.metric,
            )
            return True
        finally:
            response.release()

    async def async_verify(self, point: DeliveryPoint) -> None:
        """Read back and compare the point before the queue marks it as delivered."""
        try:
            await self._async_ensure_token(point)
            _LOGGER.debug(
                "Google Health verification request started: metric=%s method=GET",
                point.metric,
            )
            response = await self._session.async_request("GET", point_resource_url(point))
        except Exception as error:
            try:
                failure = self._delivery_failure(error)
            except Exception:
                _LOGGER.debug(
                    "Google Health verification request raised an unexpected error: "
                    "error_type=%s",
                    type(error).__name__,
                )
                raise
            _LOGGER.debug(
                "Google Health verification request failed before a response: "
                "category=%s error_type=%s",
                failure.category,
                type(error).__name__,
            )
            raise failure from error

        try:
            status = response.status
            _LOGGER.debug(
                "Google Health verification completed with HTTP status=%d: metric=%s "
                "status_class=%s",
                status,
                point.metric,
                _status_class(status),
            )
            if status == 404:
                _LOGGER.debug(
                    "Google Health verification deferred: metric=%s category=not_ready",
                    point.metric,
                )
                raise DeliveryFailure("verification_not_ready")
            if status == 403:
                _LOGGER.debug(
                    "Google Health verification forbidden: metric=%s "
                    "category=verification_forbidden",
                    point.metric,
                )
                raise DeliveryFailure("verification_forbidden", status_code=status)
            if status >= 400:
                retry_after_header = response.headers.get("Retry-After")
                retry_after = _retry_after(retry_after_header)
                category = "oauth_reauthorization_required" if status == 401 else f"http_{status}"
                _LOGGER.debug(
                    "Google Health verification response rejected: metric=%s category=%s "
                    "retry_after_present=%s retry_after_valid=%s",
                    point.metric,
                    category,
                    retry_after_header is not None,
                    retry_after is not None,
                )
                raise DeliveryFailure(category, status_code=status, retry_after=retry_after)
            try:
                payload = await response.json(content_type=None)
            except Exception as error:
                _LOGGER.debug(
                    "Google Health verification response could not be decoded: metric=%s "
                    "error_type=%s",
                    point.metric,
                    type(error).__name__,
                )
                raise
            match_reason = _verification_match_reason(payload, point)
            _LOGGER.debug(
                "Google Health verification comparison: metric=%s result=%s",
                point.metric,
                match_reason,
            )
            if match_reason != "match":
                raise DeliveryFailure("verification_mismatch", status_code=400)
            _LOGGER.debug(
                "Google Health point verified for metric=%s: comparison=match",
                point.metric,
            )
        finally:
            response.release()

    async def _async_ensure_token(self, point: DeliveryPoint) -> None:
        token_was_valid = self._session.valid_token
        _LOGGER.debug(
            "OAuth token validity check started: metric=%s token_was_valid=%s",
            point.metric,
            token_was_valid,
        )
        try:
            await self._session.async_ensure_token_valid()
        except Exception as error:
            _LOGGER.debug(
                "OAuth token validity check failed: metric=%s error_type=%s",
                point.metric,
                type(error).__name__,
            )
            raise
        if token_was_valid:
            _LOGGER.debug("OAuth token was valid; no refresh was needed: refresh_needed=false")
        else:
            _LOGGER.debug("OAuth token refresh completed: refresh_needed=true")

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


def _status_class(status: int) -> str:
    if status == 409:
        return "conflict"
    if 200 <= status <= 299:
        return "success"
    if 400 <= status <= 499:
        return "client_error"
    if 500 <= status <= 599:
        return "server_error"
    return "other"


def _boolean_marker(value: object) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "other"


def _matches_point(payload: object, point: DeliveryPoint) -> bool:
    return _verification_match_reason(payload, point) == "match"


def _verification_match_reason(payload: object, point: DeliveryPoint) -> str:
    if not isinstance(payload, dict):
        return "payload_not_object"
    name = payload.get("name")
    if not isinstance(name, str):
        return "point_name_missing_or_invalid"
    if name.rsplit("/", 1)[-1] != point.point_id:
        return "point_name_mismatch"
    metric_key = "weight" if point.metric == "weight" else "bodyFat"
    metric = payload.get(metric_key)
    if not isinstance(metric, dict):
        return "metric_missing_or_invalid"
    sample_time = metric.get("sampleTime")
    if not isinstance(sample_time, dict):
        return "sample_time_missing_or_invalid"
    sample_time_reason = _sample_time_match_reason(sample_time, point)
    if sample_time_reason is not None:
        return sample_time_reason
    value_key = "weightGrams" if point.metric == "weight" else "percentage"
    expected = point.value * Decimal("1000") if point.metric == "weight" else point.value
    if not _decimal_equals(metric.get(value_key), expected):
        return "metric_value_mismatch"
    return "match"


def _matches_sample_time(sample_time: dict[object, object], point: DeliveryPoint) -> bool:
    return _sample_time_match_reason(sample_time, point) is None


def _sample_time_match_reason(
    sample_time: dict[object, object], point: DeliveryPoint
) -> str | None:
    physical_time = sample_time.get("physicalTime")
    utc_offset = sample_time.get("utcOffset")
    if not isinstance(physical_time, str):
        return "physical_time_missing_or_invalid"
    if utc_offset != f"{point.utc_offset_seconds}s":
        return "utc_offset_mismatch"
    try:
        observed_at = datetime.fromisoformat(physical_time.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return "physical_time_invalid"
    if observed_at != point.measured_at.astimezone(UTC):
        return "physical_time_mismatch"
    return None


def _decimal_equals(value: object, expected: Decimal) -> bool:
    try:
        return Decimal(str(value)) == expected
    except InvalidOperation, TypeError, ValueError:
        return False
