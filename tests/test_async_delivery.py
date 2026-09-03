import tempfile
import unittest
from pathlib import Path

from custom_components.mi_scale_google_health.core.async_delivery import AsyncDeliveryWorker
from custom_components.mi_scale_google_health.core.delivery import DeliveryFailure
from custom_components.mi_scale_google_health.core.queue import PersistentQueue

from .helpers import MEASURED_AT, measurement


class FakeAsyncTransport:
    def __init__(
        self,
        *,
        create_outcomes: list[DeliveryFailure | bool],
        verify_outcomes: list[DeliveryFailure | None],
    ) -> None:
        self._create_outcomes = create_outcomes
        self._verify_outcomes = verify_outcomes

    async def async_create(self, _point: object) -> bool:
        outcome = self._create_outcomes.pop(0)
        if isinstance(outcome, DeliveryFailure):
            raise outcome
        return outcome

    async def async_verify(self, _point: object) -> None:
        outcome = self._verify_outcomes.pop(0)
        if outcome is not None:
            raise outcome


class AsyncDeliveryWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_create_and_persists_per_point_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = AsyncDeliveryWorker(
                queue,
                FakeAsyncTransport(
                    create_outcomes=[DeliveryFailure("server_error", status_code=503), True],
                    verify_outcomes=[None],
                ),
                jitter=lambda: 0.5,
            )

            result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.retried, result.terminal), (1, 1, 0))
            retry_point = next(
                point
                for point in item.points()
                if queue.state_for(point.point_id)[0] == "retry_wait"
            )
            self.assertEqual(
                queue.state_for(retry_point.point_id),
                ("retry_wait", 1, "server_error"),
            )

    async def test_verification_404_retries_verification_without_recreating(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = AsyncDeliveryWorker(
                queue,
                FakeAsyncTransport(
                    create_outcomes=[True, True],
                    verify_outcomes=[DeliveryFailure("verification_not_ready"), None],
                ),
                jitter=lambda: 0.5,
            )

            result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.retried), (1, 1))
            retry_point = next(
                point
                for point in item.points()
                if queue.state_for(point.point_id)[0] == "verification_pending"
            )
            self.assertEqual(queue.state_for(retry_point.point_id)[1], 1)

    async def test_reauthentication_preserves_and_resumes_the_point(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            transport = FakeAsyncTransport(
                create_outcomes=[
                    DeliveryFailure("oauth_reauthorization_required", status_code=401),
                    True,
                    True,
                ],
                verify_outcomes=[None, None],
            )
            worker = AsyncDeliveryWorker(queue, transport)

            result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.reauth_required), (1, 1))
            reauth_point = next(
                point
                for point in item.points()
                if queue.state_for(point.point_id)[0] == "reauth_pending"
            )
            self.assertEqual(queue.resume_reauth_pending(MEASURED_AT), 1)
            await worker.async_process_due(MEASURED_AT)
            with self.assertRaises(KeyError):
                queue.state_for(reauth_point.point_id)

    async def test_completed_create_accepts_forbidden_readback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            queue = PersistentQueue(Path(temp_dir) / "queue.sqlite3")
            item = measurement()
            queue.enqueue(item)
            worker = AsyncDeliveryWorker(
                queue,
                FakeAsyncTransport(
                    create_outcomes=[True, True],
                    verify_outcomes=[
                        DeliveryFailure("verification_forbidden", status_code=403),
                        DeliveryFailure("verification_forbidden", status_code=403),
                    ],
                ),
            )

            with self.assertLogs(
                "custom_components.mi_scale_google_health.core.async_delivery", level="DEBUG"
            ) as logs:
                result = await worker.async_process_due(MEASURED_AT)

            self.assertEqual((result.sent, result.retried, result.terminal), (2, 0, 0))
            for point in item.points():
                with self.assertRaises(KeyError):
                    queue.state_for(point.point_id)
            output = "\n".join(logs.output)
            self.assertIn("create_confirmed=True", output)
            self.assertIn("verification_forbidden", output)
            self.assertIn("queue_action=mark_sent", output)
            self.assertIn("value=Decimal('76.400')", output)
            self.assertNotIn(item.observation_id, output)
