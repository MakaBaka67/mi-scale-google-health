"""Async queue worker for transports whose authentication is managed by Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Protocol

from .delivery import DeliveryFailure, DeliveryResult, _backoff_seconds, _is_retryable
from .domain import DeliveryPoint
from .queue import PersistentQueue, QueuedPoint

_LOGGER = logging.getLogger(__name__)


class AsyncPointTransport(Protocol):
    async def async_create(self, point: DeliveryPoint) -> bool: ...

    async def async_verify(self, point: DeliveryPoint) -> None: ...


AsyncExecutor = Callable[..., Awaitable[Any]]


async def _default_executor(function: Callable[..., Any], *args: Any) -> Any:
    return await asyncio.to_thread(function, *args)


class AsyncDeliveryWorker:
    """Process persistent queue points without blocking Home Assistant's event loop."""

    def __init__(
        self,
        queue: PersistentQueue,
        transport: AsyncPointTransport,
        *,
        executor: AsyncExecutor = _default_executor,
        base_backoff_seconds: int = 30,
        max_backoff_seconds: int = 3600,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._queue = queue
        self._transport = transport
        self._executor = executor
        self._base_backoff_seconds = base_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._jitter = jitter

    async def async_process_due(self, now: datetime) -> DeliveryResult:
        sent = retried = terminal = reauth_required = 0
        due = await self._executor(self._queue.due, now)
        state_counts: dict[str, int] = {}
        for queued in due:
            state_counts[queued.state] = state_counts.get(queued.state, 0) + 1
        _LOGGER.debug(
            "Delivery worker found %d due point(s): states=%s",
            len(due),
            ",".join(f"{state}={count}" for state, count in sorted(state_counts.items()))
            or "none",
        )
        for queued in due:
            outcome, requires_reauth = await self._async_deliver_one(queued, now)
            if outcome == "sent":
                sent += 1
            elif outcome == "retry":
                retried += 1
            else:
                terminal += 1
                reauth_required += requires_reauth
        result = DeliveryResult(
            sent=sent,
            retried=retried,
            terminal=terminal,
            reauth_required=reauth_required,
        )
        _LOGGER.debug(
            "Delivery worker finished: sent=%d retried=%d terminal=%d reauth_required=%d",
            result.sent,
            result.retried,
            result.terminal,
            result.reauth_required,
        )
        return result

    async def _async_deliver_one(self, queued: QueuedPoint, now: datetime) -> tuple[str, int]:
        create_confirmed = False
        try:
            _LOGGER.debug(
                "Sending queued metric=%s attempt=%d: state=%s mode=%s point=%s",
                queued.point.metric,
                queued.attempts + 1,
                queued.state,
                (
                    "verification_only"
                    if queued.state == "verification_pending"
                    else "create_then_verify"
                ),
                _point_debug_summary(queued.point),
            )
            if queued.state == "verification_pending":
                await self._transport.async_verify(queued.point)
                _LOGGER.debug(
                    "Delivery point verification succeeded: metric=%s state=%s",
                    queued.point.metric,
                    queued.state,
                )
            else:
                create_confirmed = await self._transport.async_create(queued.point)
                _LOGGER.debug(
                    "Delivery point create completed: metric=%s confirmed=%s",
                    queued.point.metric,
                    create_confirmed,
                )
                await self._transport.async_verify(queued.point)
                _LOGGER.debug(
                    "Delivery point verification succeeded: metric=%s state=%s",
                    queued.point.metric,
                    queued.state,
                )
        except DeliveryFailure as failure:
            retryable = _is_retryable(failure)
            _LOGGER.debug(
                "Delivery point failed: metric=%s state=%s category=%s status_code=%s "
                "create_confirmed=%s retryable=%s",
                queued.point.metric,
                queued.state,
                failure.category,
                failure.status_code,
                create_confirmed,
                retryable,
            )
            if create_confirmed and failure.category == "verification_forbidden":
                await self._executor(self._queue.mark_sent, queued.point.point_id, now)
                _LOGGER.debug(
                    "Queued metric=%s accepted after a completed create operation; "
                    "readback is forbidden: queue_action=mark_sent",
                    queued.point.metric,
                )
                return "sent", 0
            if failure.category == "oauth_reauthorization_required":
                await self._executor(self._queue.mark_reauth_pending, queued.point.point_id)
                _LOGGER.debug(
                    "Queued metric=%s awaits OAuth reauthorization: queue_action=reauth_pending",
                    queued.point.metric,
                )
                return "terminal", 1
            if retryable:
                attempts = queued.attempts + 1
                delay = _backoff_seconds(
                    attempts,
                    retry_after=failure.retry_after,
                    base=self._base_backoff_seconds,
                    maximum=self._max_backoff_seconds,
                    jitter=self._jitter(),
                )
                await self._executor(
                    partial(
                        self._queue.schedule_retry,
                        queued.point.point_id,
                        attempts=attempts,
                        next_attempt_at=now + timedelta(seconds=delay),
                        error_category=failure.category,
                        verification_pending=(
                            queued.state == "verification_pending"
                            or failure.category == "verification_not_ready"
                        ),
                    )
                )
                _LOGGER.debug(
                    "Queued metric=%s scheduled for retry: category=%s attempt=%d delay_seconds=%d",
                    queued.point.metric,
                    failure.category,
                    attempts,
                    delay,
                )
                return "retry", 0
            await self._executor(self._queue.mark_terminal, queued.point.point_id, failure.category)
            _LOGGER.debug(
                "Queued metric=%s marked terminal: category=%s queue_action=mark_terminal",
                queued.point.metric,
                failure.category,
            )
            return "terminal", int(failure.category == "oauth_reauthorization_required")
        except Exception as error:
            _LOGGER.debug(
                "Delivery point raised an unexpected error: metric=%s state=%s error_type=%s",
                queued.point.metric,
                queued.state,
                type(error).__name__,
            )
            raise
        await self._executor(self._queue.mark_sent, queued.point.point_id, now)
        _LOGGER.debug(
            "Queued metric=%s marked sent: queue_action=mark_sent",
            queued.point.metric,
        )
        return "sent", 0


def _point_debug_summary(point: DeliveryPoint) -> str:
    """Return point values/times only while this integration is explicitly in DEBUG."""
    if not _LOGGER.isEnabledFor(logging.DEBUG):
        return "values_redacted=true"
    return (
        f"value={point.value!r}"
        f" measured_at={point.measured_at.isoformat()}"
        f" utc_offset_seconds={point.utc_offset_seconds}"
    )
