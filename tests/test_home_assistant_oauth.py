from datetime import UTC, datetime
from decimal import Decimal
import unittest

from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.domain import DeliveryPoint
from custom_components.mi_scale_google_health.home_assistant_oauth import (
    HomeAssistantGoogleHealthTransport,
)


class FakeResponse:
    def __init__(self, status: int = 200, retry_after: str | None = None) -> None:
        self.status = status
        self.headers = {} if retry_after is None else {"Retry-After": retry_after}
        self.released = False

    def release(self) -> None:
        self.released = True


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, str, object]] = []
        self.valid_token = True
        self.ensure_calls = 0

    async def async_ensure_token_valid(self) -> None:
        self.ensure_calls += 1
        self.valid_token = True

    async def async_request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((method, url, kwargs["json"]))
        return self.response


class HomeAssistantOAuthTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_session_for_authenticated_weight_create(self) -> None:
        point = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-weight",
            observation_id="a" * 32,
            metric="weight",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("76.4"),
        )
        response = FakeResponse()
        session = FakeSession(response)

        await HomeAssistantGoogleHealthTransport(session).async_send(point)

        self.assertEqual(session.calls[0][0], "POST")
        self.assertTrue(session.calls[0][1].endswith("/dataTypes/weight/dataPoints"))
        self.assertEqual(session.calls[0][2]["weight"]["weightGrams"], 76400.0)
        self.assertEqual(session.ensure_calls, 1)
        self.assertTrue(response.released)

    async def test_accepts_conflict_for_an_idempotent_create(self) -> None:
        point = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-weight",
            observation_id="a" * 32,
            metric="weight",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("76.4"),
        )
        response = FakeResponse(status=409)

        await HomeAssistantGoogleHealthTransport(FakeSession(response)).async_send(point)

        self.assertTrue(response.released)

    async def test_refresh_check_logging_does_not_emit_token_or_measurement(self) -> None:
        point = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-body-fat",
            observation_id="a" * 32,
            metric="body-fat",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("18.2"),
        )
        session = FakeSession(FakeResponse())
        session.valid_token = False

        with self.assertLogs(
            "custom_components.mi_scale_google_health.home_assistant_oauth", level="DEBUG"
        ) as logs:
            await HomeAssistantGoogleHealthTransport(session).async_send(point)

        output = "\n".join(logs.output)
        self.assertIn("OAuth token refresh completed", output)
        self.assertNotIn("18.2", output)
        self.assertNotIn("aaaaaaaa", output)

    async def test_maps_rate_limit_without_response_body(self) -> None:
        point = DeliveryPoint(
            point_id="msgh-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-body-fat",
            observation_id="a" * 32,
            metric="body-fat",
            measured_at=datetime(2026, 7, 11, 7, 30, tzinfo=UTC),
            value=Decimal("18.2"),
        )
        response = FakeResponse(status=429, retry_after="61")
        with self.assertRaises(DeliveryFailure) as raised:
            await HomeAssistantGoogleHealthTransport(FakeSession(response)).async_send(point)
        self.assertEqual(raised.exception.category, "http_429")
        self.assertEqual(raised.exception.retry_after, 61)
        self.assertTrue(response.released)
