"""Google Health URLs and payload serialization shared by the HA OAuth transport."""

from __future__ import annotations

from decimal import Decimal

from .domain import DeliveryPoint

API_BASE_URL = "https://health.googleapis.com/v4"


def point_collection_url(point: DeliveryPoint) -> str:
    """Return the collection endpoint used to create a data point."""
    return f"{API_BASE_URL}/users/me/dataTypes/{point.metric}/dataPoints"


def point_resource_url(point: DeliveryPoint) -> str:
    """Return the deterministic resource endpoint used for read verification."""
    return f"{point_collection_url(point)}/{point.point_id}"


def point_body(
    point: DeliveryPoint,
    *,
    manufacturer: str = "Xiaomi",
    display_name: str = "Mi Body Composition Scale 2",
) -> dict[str, object]:
    """Serialize a single identifiable point without including local source identifiers."""
    sample_time = {
        "physicalTime": _rfc3339_utc(point.measured_at.isoformat()),
        "utcOffset": f"{point.utc_offset_seconds}s",
    }
    body: dict[str, object] = {
        "name": f"users/me/dataTypes/{point.metric}/dataPoints/{point.point_id}",
        "dataSource": {
            "recordingMethod": "ACTIVELY_MEASURED",
            "device": {
                "formFactor": "SCALE",
                "manufacturer": manufacturer,
                "displayName": display_name,
            },
        },
    }
    if point.metric == "weight":
        body["weight"] = {
            "sampleTime": sample_time,
            "weightGrams": float(point.value * Decimal("1000")),
        }
    elif point.metric == "body-fat":
        body["bodyFat"] = {"sampleTime": sample_time, "percentage": float(point.value)}
    else:
        raise ValueError(f"unsupported metric: {point.metric}")
    return body


def _rfc3339_utc(value: str) -> str:
    return value.replace("+00:00", "Z")
