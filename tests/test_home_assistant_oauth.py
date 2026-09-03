import unittest
from datetime import UTC, datetime
from decimal import Decimal

from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.domain import DeliveryPoint
from custom_components.mi_scale_google_health.home_assistant_oauth import (
    HomeAssistantGoogleHealthTransport,
)


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        payload: object | None = None,
        retry_after: str | None = None,
    ) -> None:
        self.status = status
        self.headers = {} if retry_after is None else {"Retry-After": retry_after}
        self._payload = {} if payload is None else payload
        self.released = False

    async def json(self, **_kwargs: object) -> object:
        return self._payload

    def release(self) -> None:
        self.released = True


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, object]]] = []
        self.valid_token = True
        self.ensure_calls = 0

    async def async_ensure_token_valid(self) -> None:
        self.ensure_calls += 1
        self.valid_token = True

    async def async_request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


def _point() -> DeliveryPoint:
    return DeliveryPoint(
        point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-weight",
        observation_id="a" * 32,
        metric="weight",
        measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
        value=Decimal("76.4"),
        utc_offset_seconds=7200,
    )


def _verified_payload(point: DeliveryPoint) -> dict[str, object]:
    return {
        "name": f"users/opaque/dataTypes/weight/dataPoints/{point.point_id}",
        "weight": {
            "weightGrams": 76400.0,
            "sampleTime": {"physicalTime": "2026-07-11T07:30:00Z", "utcOffset": "7200s"},
        },
    }


class HomeAssistantOAuthTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_then_verifies_matching_weight(self) -> None:
        point = _point()
        create = FakeResponse(payload={"done": True, "response": {}})
        verify = FakeResponse(payload=_verified_payload(point))
        session = FakeSession([create, verify])
        transport = HomeAssistantGoogleHealthTransport(session)

        self.assertTrue(await transport.async_create(point))
        await transport.async_verify(point)

        self.assertEqual([call[0] for call in session.calls], ["POST", "GET"])
        self.assertTrue(session.calls[0][1].endswith("/dataTypes/weight/dataPoints"))
        self.assertTrue(session.calls[1][1].endswith(point.point_id))
        self.assertEqual(session.calls[0][2]["json"]["weight"]["weightGrams"], 76400.0)
        self.assertTrue(create.released)
        self.assertTrue(verify.released)

    async def test_pending_operation_enters_verification_retry_without_reading_early(self) -> None:
        point = _point()
        session = FakeSession([FakeResponse(payload={"done": False})])

        with self.assertRaises(DeliveryFailure) as raised:
            await HomeAssistantGoogleHealthTransport(session).async_create(point)

        self.assertEqual(raised.exception.category, "verification_not_ready")
        self.assertEqual([call[0] for call in session.calls], ["POST"])

    async def test_conflict_requires_read_verification(self) -> None:
        point = _point()
        create = FakeResponse(status=409)
        verify = FakeResponse(payload=_verified_payload(point))
        session = FakeSession([create, verify])
        transport = HomeAssistantGoogleHealthTransport(session)

        self.assertFalse(await transport.async_create(point))
        await transport.async_verify(point)

        self.assertEqual([call[0] for call in session.calls], ["POST", "GET"])

    async def test_operation_error_and_mismatched_read_are_not_accepted(self) -> None:
        point = _point()
        with self.assertRaises(DeliveryFailure) as operation_error:
            await HomeAssistantGoogleHealthTransport(
                FakeSession([FakeResponse(payload={"done": True, "error": {}})])
            ).async_create(point)
        self.assertEqual(operation_error.exception.category, "operation_error")

        mismatched = _verified_payload(point)
        mismatched["weight"]["weightGrams"] = 1.0
        with self.assertLogs(
            "custom_components.mi_scale_google_health.home_assistant_oauth", level="DEBUG"
        ) as logs, self.assertRaises(DeliveryFailure) as verification_error:
            await HomeAssistantGoogleHealthTransport(
                FakeSession([FakeResponse(payload=mismatched)])
            ).async_verify(point)
        self.assertEqual(verification_error.exception.category, "verification_mismatch")
        output = "\n".join(logs.output)
        self.assertIn("result=metric_value_mismatch", output)
        self.assertNotIn("76.4", output)
        self.assertNotIn("aaaaaaaa", output)

    async def test_404_verification_is_retriable_and_logs_are_redacted(self) -> None:
        point = _point()
        session = FakeSession([FakeResponse(status=404)])
        session.valid_token = False
        with (
            self.assertLogs(
                "custom_components.mi_scale_google_health.home_assistant_oauth", level="DEBUG"
            ) as logs,
            self.assertRaises(DeliveryFailure) as raised,
        ):
            await HomeAssistantGoogleHealthTransport(session).async_verify(point)

        self.assertEqual(raised.exception.category, "verification_not_ready")
        output = "\n".join(logs.output)
        self.assertIn("OAuth token refresh completed", output)
        self.assertNotIn("76.4", output)
        self.assertNotIn("aaaaaaaa", output)

    async def test_maps_rate_limit_without_response_body(self) -> None:
        with self.assertRaises(DeliveryFailure) as raised:
            await HomeAssistantGoogleHealthTransport(
                FakeSession([FakeResponse(status=429, retry_after="61")])
            ).async_create(_point())
        self.assertEqual(raised.exception.category, "http_429")
        self.assertEqual(raised.exception.retry_after, 61)

    async def test_http_401_requires_reauthorization(self) -> None:
        with self.assertRaises(DeliveryFailure) as raised:
            await HomeAssistantGoogleHealthTransport(
                FakeSession([FakeResponse(status=401)])
            ).async_verify(_point())
        self.assertEqual(raised.exception.category, "oauth_reauthorization_required")

    async def test_403_readback_is_reported_without_exposing_measurement_data(self) -> None:
        point = _point()
        response = FakeResponse(status=403)
        session = FakeSession([response])

        with self.assertRaises(DeliveryFailure) as raised:
            await HomeAssistantGoogleHealthTransport(session).async_verify(point)

        self.assertEqual(raised.exception.category, "verification_forbidden")
        self.assertTrue(response.released)
