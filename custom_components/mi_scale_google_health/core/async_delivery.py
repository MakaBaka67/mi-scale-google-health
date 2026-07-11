"""Async queue worker for transports whose authentication is managed by Home Assistant."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial
import logging
import random
from typing import Any, Protocol

from .delivery import DeliveryFailure, DeliveryResult, _backoff_seconds, _is_retryable
from .domain import DeliveryPoint
from .queue import PersistentQueue, QueuedPoint


_LOGGER = logging.getLogger(__name__)


class AsyncPointTransport(Protocol):
    async def async_send(self, point: DeliveryPoint) -> None: ...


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
        _LOGGER.debug("Delivery worker found %d due point(s)", len(due))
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
        try:
            _LOGGER.debug("Sending queued metric=%s attempt=%d", queued.point.metric, queued.attempts + 1)
            await self._transport.async_send(queued.point)
        except DeliveryFailure as failure:
            if _is_retryable(failure):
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
            await self._executor(
                self._queue.mark_terminal, queued.point.point_id, failure.category
            )
            _LOGGER.debug(
                "Queued metric=%s marked terminal: category=%s",
                queued.point.metric,
                failure.category,
            )
            return "terminal", int(failure.category == "oauth_reauthorization_required")
        await self._executor(self._queue.mark_sent, queued.point.point_id)
        _LOGGER.debug("Queued metric=%s marked sent", queued.point.metric)
        return "sent", 0
