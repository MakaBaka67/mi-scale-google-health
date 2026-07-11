from datetime import UTC, datetime
from decimal import Decimal
import json
import unittest
from urllib.error import HTTPError

from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.domain import DeliveryPoint
from custom_components.mi_scale_google_health.core.google_health import GoogleHealthRestTransport


class FakeResponse:
    status = 200

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class GoogleHealthTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.weight = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-weight",
            observation_id="a" * 32,
            metric="weight",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("76.4"),
        )

    def test_creates_idempotent_weight_with_original_timestamp(self) -> None:
        captured: list[object] = []
        response = FakeResponse()

        def opener(request: object, *, timeout: float) -> FakeResponse:
            captured.extend([request, timeout])
            return response

        transport = GoogleHealthRestTransport(opener=opener)
        transport.send(self.weight, "synthetic-access-token")

        request = captured[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertTrue(request.full_url.endswith("/dataTypes/weight/dataPoints"))
        body = json.loads(request.data)
        self.assertIn("/dataTypes/weight/dataPoints/msgh-", body["name"])
        self.assertEqual(body["weight"]["weightGrams"], 76400.0)
        self.assertEqual(body["weight"]["sampleTime"]["physicalTime"], "2026-07-11T07:30:00Z")
        self.assertEqual(body["weight"]["sampleTime"]["utcOffset"], "0s")
        self.assertEqual(body["dataSource"]["device"]["formFactor"], "SCALE")
        self.assertTrue(response.closed)

    def test_serializes_body_fat_and_redacts_http_failure_body(self) -> None:
        body_fat = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-body-fat",
            observation_id="a" * 32,
            metric="body-fat",
            measured_at=self.weight.measured_at,
            value=Decimal("18.2"),
        )
        transport = GoogleHealthRestTransport()
        payload = transport.point_body(body_fat)
        self.assertEqual(payload["bodyFat"]["percentage"], 18.2)

        def rejected(*_args: object, **_kwargs: object) -> object:
            raise HTTPError("https://example.invalid", 429, "ignored", {"Retry-After": "61"}, None)

        with self.assertRaises(DeliveryFailure) as raised:
            GoogleHealthRestTransport(opener=rejected).send(body_fat, "synthetic-access-token")
        self.assertEqual(raised.exception.category, "http_429")
        self.assertEqual(raised.exception.retry_after, 61)

    def test_accepts_conflict_for_a_previously_created_point(self) -> None:
        def duplicate(*_args: object, **_kwargs: object) -> object:
            raise HTTPError("https://example.invalid", 409, "ignored", {}, None)

        GoogleHealthRestTransport(opener=duplicate).send(self.weight, "synthetic-access-token")
