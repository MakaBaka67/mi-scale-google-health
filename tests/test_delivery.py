from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure, DeliveryWorker
from custom_components.mi_scale_google_health.core.domain import DeliveryPoint
from custom_components.mi_scale_google_health.core.queue import PersistentQueue

from .helpers import MEASURED_AT, measurement


class FakeTokenProvider:
    def __init__(self) -> None:
        self.refreshes = 0

    def access_token(self, *, force_refresh: bool = False) -> str:
        if force_refresh:
            self.refreshes += 1
            return "fresh-token"
        return "expired-token"


class FakeTransport:
    def __init__(self, outcomes: list[DeliveryFailure | None]) -> None:
        self.outcomes = outcomes
        self.sent: list[tuple[DeliveryPoint, str]] = []

    def send(self, point: DeliveryPoint, access_token: str) -> None:
        self.sent.append((point, access_token))
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome


class DeliveryTests(unittest.TestCase):
    def test_retry_persists_then_sends_after_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            transport = FakeTransport([DeliveryFailure("server_error", status_code=503)] + [None] * 3)
            worker = DeliveryWorker(
                queue,
                FakeTokenProvider(),
                transport,
                base_backoff_seconds=30,
                jitter=lambda: 0.5,
            )

            first = worker.process_due(MEASURED_AT)
            self.assertEqual((first.sent, first.retried, first.terminal), (1, 1, 0))
            retry_point = next(point for point in item.points() if queue.state_for(point.point_id)[0] == "retry_wait")
            self.assertEqual(queue.state_for(retry_point.point_id), ("retry_wait", 1, "server_error"))

            second = worker.process_due(MEASURED_AT + timedelta(seconds=30))
            self.assertEqual((second.sent, second.retried, second.terminal), (1, 0, 0))
            self.assertEqual(queue.state_for(retry_point.point_id), ("sent", 1, None))

    def test_401_refreshes_once_with_mocked_oauth_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            tokens = FakeTokenProvider()
            transport = FakeTransport([DeliveryFailure("unauthorized", status_code=401), None, None])
            worker = DeliveryWorker(queue, tokens, transport)

            result = worker.process_due(MEASURED_AT)
            self.assertEqual((result.sent, result.retried, result.terminal), (2, 0, 0))
            self.assertEqual(tokens.refreshes, 1)
            self.assertEqual(transport.sent[1][1], "fresh-token")
            self.assertEqual(transport.sent[0][0].measured_at, MEASURED_AT)

    def test_retry_after_takes_precedence_over_exponential_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = DeliveryWorker(
                queue,
                FakeTokenProvider(),
                FakeTransport([DeliveryFailure("rate_limited", status_code=429, retry_after=17), None, None]),
                base_backoff_seconds=30,
                jitter=lambda: 1.0,
            )

            worker.process_due(MEASURED_AT)
            self.assertEqual(len(queue.due(MEASURED_AT + timedelta(seconds=16))), 0)
            self.assertEqual(len(queue.due(MEASURED_AT + timedelta(seconds=17))), 1)

    def test_non_retryable_error_is_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = DeliveryWorker(
                queue,
                FakeTokenProvider(),
                FakeTransport([DeliveryFailure("invalid_payload", status_code=400), None]),
            )

            result = worker.process_due(MEASURED_AT)
            self.assertEqual((result.sent, result.retried, result.terminal), (1, 0, 1))
            failed = next(point for point in item.points() if queue.state_for(point.point_id)[0] == "failed_terminal")
            self.assertEqual(queue.state_for(failed.point_id), ("failed_terminal", 0, "invalid_payload"))
