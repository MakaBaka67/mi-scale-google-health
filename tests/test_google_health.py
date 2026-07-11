import unittest
from datetime import UTC, datetime
from decimal import Decimal

from custom_components.mi_scale_google_health.core.domain import DeliveryPoint
from custom_components.mi_scale_google_health.core.google_health import (
    point_body,
    point_collection_url,
    point_resource_url,
)


class GoogleHealthPayloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.weight = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-weight",
            observation_id="a" * 32,
            metric="weight",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("76.4"),
            utc_offset_seconds=7200,
        )

    def test_serializes_identifiable_weight_with_original_timestamp(self) -> None:
        payload = point_body(self.weight)

        self.assertEqual(point_collection_url(self.weight).rsplit("/", 1)[-1], "dataPoints")
        self.assertTrue(point_resource_url(self.weight).endswith(self.weight.point_id))
        self.assertIn(f"/dataPoints/{self.weight.point_id}", payload["name"])
        self.assertEqual(payload["weight"]["weightGrams"], 76400.0)
        self.assertEqual(payload["weight"]["sampleTime"]["physicalTime"], "2026-07-11T07:30:00Z")
        self.assertEqual(payload["weight"]["sampleTime"]["utcOffset"], "7200s")
        self.assertEqual(payload["dataSource"]["device"]["formFactor"], "SCALE")

    def test_serializes_body_fat(self) -> None:
        body_fat = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-body-fat",
            observation_id="a" * 32,
            metric="body-fat",
            measured_at=self.weight.measured_at,
            value=Decimal("18.2"),
        )
        self.assertEqual(point_body(body_fat)["bodyFat"]["percentage"], 18.2)
