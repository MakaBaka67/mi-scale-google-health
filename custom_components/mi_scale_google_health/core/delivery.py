"""Transport-independent queue worker with bounded exponential backoff."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import random
from typing import Callable, Protocol

from .domain import DeliveryPoint
from .queue import PersistentQueue, QueuedPoint


class DeliveryFailure(Exception):
    """Represents a redacted cloud failure category, never a response body."""

    def __init__(self, category: str, *, status_code: int | None = None, retry_after: int | None = None):
        super().__init__(category)
        self.category = category
        self.status_code = status_code
        self.retry_after = retry_after


class TokenProvider(Protocol):
    def access_token(self, *, force_refresh: bool = False) -> str: ...


class GoogleHealthTransport(Protocol):
    def send(self, point: DeliveryPoint, access_token: str) -> None: ...


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    sent: int = 0
    retried: int = 0
    terminal: int = 0
    reauth_required: int = 0


class DeliveryWorker:
    """Sends each metric separately so restart recovery can resume safely."""

    def __init__(
        self,
        queue: PersistentQueue,
        token_provider: TokenProvider,
        transport: GoogleHealthTransport,
        *,
        base_backoff_seconds: int = 30,
        max_backoff_seconds: int = 3600,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._queue = queue
        self._token_provider = token_provider
        self._transport = transport
        self._base_backoff_seconds = base_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._jitter = jitter

    def process_due(self, now: datetime) -> DeliveryResult:
        sent = retried = terminal = 0
        for queued in self._queue.due(now):
            outcome = self._deliver_one(queued, now)
            if outcome == "sent":
                sent += 1
            elif outcome == "retry":
                retried += 1
            else:
                terminal += 1
        return DeliveryResult(sent=sent, retried=retried, terminal=terminal)

    def _deliver_one(self, queued: QueuedPoint, now: datetime) -> str:
        try:
            self._send_with_one_refresh(queued.point)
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
                self._queue.schedule_retry(
                    queued.point.point_id,
                    attempts=attempts,
                    next_attempt_at=now + timedelta(seconds=delay),
                    error_category=failure.category,
                )
                return "retry"
            self._queue.mark_terminal(queued.point.point_id, failure.category)
            return "terminal"
        self._queue.mark_sent(queued.point.point_id)
        return "sent"

    def _send_with_one_refresh(self, point: DeliveryPoint) -> None:
        token = self._token_provider.access_token()
        try:
            self._transport.send(point, token)
        except DeliveryFailure as failure:
            if failure.status_code != 401:
                raise
            refreshed_token = self._token_provider.access_token(force_refresh=True)
            self._transport.send(point, refreshed_token)


def _is_retryable(failure: DeliveryFailure) -> bool:
    return failure.status_code is None or failure.status_code == 429 or (
        failure.status_code is not None and 500 <= failure.status_code <= 599
    )


def _backoff_seconds(
    attempts: int, *, retry_after: int | None, base: int, maximum: int, jitter: float
) -> int:
    if retry_after is not None and retry_after > 0:
        return min(retry_after, maximum)
    capped = min(base * (2 ** (attempts - 1)), maximum)
    bounded_jitter = min(max(jitter, 0.0), 1.0)
    return max(1, int(capped * (0.5 + bounded_jitter)))
