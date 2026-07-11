"""Transport-independent queue worker with bounded exponential backoff."""

from __future__ import annotations

from dataclasses import dataclass


class DeliveryFailure(Exception):
    """Represents a redacted cloud failure category, never a response body."""

    def __init__(
        self,
        category: str,
        *,
        status_code: int | None = None,
        retry_after: int | None = None,
    ):
        super().__init__(category)
        self.category = category
        self.status_code = status_code
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    sent: int = 0
    retried: int = 0
    terminal: int = 0
    reauth_required: int = 0


def _is_retryable(failure: DeliveryFailure) -> bool:
    return (
        failure.status_code is None
        or failure.status_code == 429
        or (failure.status_code is not None and 500 <= failure.status_code <= 599)
    )


def _backoff_seconds(
    attempts: int, *, retry_after: int | None, base: int, maximum: int, jitter: float
) -> int:
    if retry_after is not None and retry_after > 0:
        return min(retry_after, maximum)
    capped = min(base * (2 ** (attempts - 1)), maximum)
    bounded_jitter = min(max(jitter, 0.0), 1.0)
    return max(1, int(capped * (0.5 + bounded_jitter)))
