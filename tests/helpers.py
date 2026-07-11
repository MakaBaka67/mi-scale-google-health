from datetime import UTC, datetime

from custom_components.mi_scale_google_health.core.domain import CanonicalMeasurement, create_measurement


KEY = b"test-fingerprint-key-must-be-at-least-32-bytes"
MEASURED_AT = datetime(2026, 7, 11, 7, 30, tzinfo=UTC)


def measurement(
    *, observation_id: str = "a" * 32, measured_at: datetime = MEASURED_AT, utc_offset_seconds: int = 0
) -> CanonicalMeasurement:
    return create_measurement(
        source_id="scale-opaque-id",
        measured_at=measured_at,
        received_at=measured_at,
        weight="76.4",
        weight_unit="kg",
        body_fat_pct="18.2",
        impedance_ohms="510.3",
        fingerprint_key=KEY,
        observation_id=observation_id,
        utc_offset_seconds=utc_offset_seconds,
    )
