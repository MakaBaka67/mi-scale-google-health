from datetime import UTC, datetime
from decimal import Decimal
import unittest

from custom_components.mi_scale_google_health.core.domain import MeasurementValidationError, create_measurement

from .helpers import KEY, MEASURED_AT, measurement


class DomainTests(unittest.TestCase):
    def test_normalises_weight_and_preserves_original_timestamp(self) -> None:
        item = create_measurement(
            source_id="scale-opaque-id",
            measured_at=datetime(2026, 7, 11, 9, 30, tzinfo=UTC),
            received_at=datetime(2026, 7, 11, 9, 30, 2, tzinfo=UTC),
            weight="168.4301",
            weight_unit="lb",
            body_fat_pct="18.246",
            impedance_ohms=None,
            fingerprint_key=KEY,
            observation_id="b" * 32,
            utc_offset_seconds=7200,
        )
        self.assertEqual(item.weight_kg, Decimal("76.399"))
        self.assertEqual(item.body_fat_pct, Decimal("18.25"))
        self.assertEqual(item.measured_at, datetime(2026, 7, 11, 9, 30, tzinfo=UTC))
        self.assertEqual(item.utc_offset_seconds, 7200)
        self.assertEqual(item.points()[0].utc_offset_seconds, 7200)
        self.assertEqual(item.points()[0].payload()["physical_time"], "2026-07-11T09:30:00+00:00")

    def test_fingerprint_is_stable_within_broadcast_bucket(self) -> None:
        first = measurement()
        second = measurement(observation_id="c" * 32, measured_at=MEASURED_AT.replace(second=20))
        self.assertEqual(first.fingerprint, second.fingerprint)
        self.assertNotEqual(first.observation_id, second.observation_id)

    def test_rejects_unzoned_time_and_unrealistic_values(self) -> None:
        with self.assertRaises(MeasurementValidationError):
            create_measurement(
                source_id="scale",
                measured_at=datetime(2026, 7, 11, 7, 30),
                received_at=MEASURED_AT,
                weight="76.4",
                weight_unit="kg",
                body_fat_pct="18.2",
                impedance_ohms=None,
                fingerprint_key=KEY,
            )
        with self.assertRaises(MeasurementValidationError):
            create_measurement(
                source_id="scale",
                measured_at=MEASURED_AT,
                received_at=MEASURED_AT,
                weight="76.4",
                weight_unit="kg",
                body_fat_pct="18.2",
                impedance_ohms=None,
                fingerprint_key=KEY,
                utc_offset_seconds=64801,
            )
        with self.assertRaises(MeasurementValidationError):
            create_measurement(
                source_id="scale",
                measured_at=MEASURED_AT,
                received_at=MEASURED_AT,
                weight="76.4",
                weight_unit="kg",
                body_fat_pct="99",
                impedance_ohms=None,
                fingerprint_key=KEY,
            )
