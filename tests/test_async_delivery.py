from pathlib import Path
import tempfile
import unittest

from custom_components.mi_scale_google_health.core.async_delivery import AsyncDeliveryWorker
from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.queue import PersistentQueue

from .helpers import MEASURED_AT, measurement


class FakeAsyncTransport:
    def __init__(self, outcomes: list[DeliveryFailure | None]) -> None:
        self._outcomes = outcomes

    async def async_send(self, _point: object) -> None:
        outcome = self._outcomes.pop(0)
        if outcome is not None:
            raise outcome


class AsyncDeliveryWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_and_persists_per_point_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = AsyncDeliveryWorker(
                queue,
                FakeAsyncTransport([DeliveryFailure("server_error", status_code=503), None, None]),
                jitter=lambda: 0.5,
            )

            result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.retried, result.terminal), (1, 1, 0))
            retry_point = next(
                point for point in item.points() if queue.state_for(point.point_id)[0] == "retry_wait"
            )
            self.assertEqual(queue.state_for(retry_point.point_id), ("retry_wait", 1, "server_error"))

    async def test_marks_reauthentication_requirement_without_retrying(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            queue.enqueue(measurement())
            worker = AsyncDeliveryWorker(
                queue,
                FakeAsyncTransport(
                    [DeliveryFailure("oauth_reauthorization_required", status_code=401), None]
                ),
            )

            result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.retried, result.terminal, result.reauth_required), (1, 0, 1, 1))
