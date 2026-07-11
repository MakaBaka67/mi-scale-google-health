"""Minimal Google Health REST transport using the standard-library HTTPS client."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .delivery import DeliveryFailure
from .domain import DeliveryPoint


API_BASE_URL = "https://health.googleapis.com/v4"


class GoogleHealthRestTransport:
    """Serialize weight and body-fat points without logging health data or tokens."""

    def __init__(
        self,
        *,
        manufacturer: str = "Xiaomi",
        display_name: str = "Mi Body Composition Scale 2",
        opener: Callable[..., Any] = urlopen,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._manufacturer = manufacturer
        self._display_name = display_name
        self._opener = opener
        self._timeout_seconds = timeout_seconds

    def send(self, point: DeliveryPoint, access_token: str) -> None:
        """Create one identifiable point; duplicate IDs are already delivered points."""
        request = Request(
            url=point_url(point),
            data=json.dumps(
                self.point_body(point), separators=(",", ":")
            ).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            response = self._opener(request, timeout=self._timeout_seconds)
        except HTTPError as error:
            try:
                if error.code == 409:
                    return
                raise DeliveryFailure(
                    f"http_{error.code}",
                    status_code=error.code,
                    retry_after=_retry_after(error.headers),
                ) from error
            finally:
                error.close()
        except URLError as error:
            raise DeliveryFailure("network_error") from error

        try:
            status = getattr(response, "status", 200)
            if status == 409:
                return
            if status >= 400:
                raise DeliveryFailure(f"http_{status}", status_code=status)
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()

    def point_body(self, point: DeliveryPoint) -> dict[str, object]:
        """Expose the serializer for deterministic local contract tests only."""
        return point_body(point, manufacturer=self._manufacturer, display_name=self._display_name)


def point_url(point: DeliveryPoint) -> str:
    """Return the collection endpoint used to create a data point."""
    return f"{API_BASE_URL}/users/me/dataTypes/{point.metric}/dataPoints"


def point_body(
    point: DeliveryPoint,
    *,
    manufacturer: str = "Xiaomi",
    display_name: str = "Mi Body Composition Scale 2",
) -> dict[str, object]:
    sample_time = {
        "physicalTime": _rfc3339_utc(point.measured_at.isoformat()),
        "utcOffset": f"{point.utc_offset_seconds}s",
    }
    data_source = {
        "recordingMethod": "ACTIVELY_MEASURED",
        "device": {
            "formFactor": "SCALE",
            "manufacturer": manufacturer,
            "displayName": display_name,
        },
    }
    body: dict[str, object] = {
        "name": f"users/me/dataTypes/{point.metric}/dataPoints/{point.point_id}",
        "dataSource": data_source,
    }
    if point.metric == "weight":
        body["weight"] = {"sampleTime": sample_time, "weightGrams": float(point.value * Decimal("1000"))}
    elif point.metric == "body-fat":
        body["bodyFat"] = {"sampleTime": sample_time, "percentage": float(point.value)}
    else:
        raise ValueError(f"unsupported metric: {point.metric}")
    return body


def _rfc3339_utc(value: str) -> str:
    return value.replace("+00:00", "Z")


def _retry_after(headers: Any) -> int | None:
    if headers is None:
        return None
    value = headers.get("Retry-After")
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None
