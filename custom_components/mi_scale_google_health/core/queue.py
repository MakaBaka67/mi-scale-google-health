"""Small durable SQLite queue for health measurements and per-point delivery state."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
import os
from pathlib import Path
import sqlite3
from typing import Iterator

from .domain import CanonicalMeasurement, DeliveryPoint


@dataclass(frozen=True, slots=True)
class QueuedPoint:
    point: DeliveryPoint
    state: str
    attempts: int
    next_attempt_at: datetime


class PersistentQueue:
    """Persists health values locally; values are never emitted by this module's logs."""

    def __init__(self, database_path: Path) -> None:
        self._path = database_path
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self._path.parent, 0o700)
        self._create_schema()
        os.chmod(self._path, 0o600)

    def enqueue(self, measurement: CanonicalMeasurement) -> bool:
        """Store a measurement before delivery. False means its HMAC was already seen."""
        with self._connection() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO observations (
                        observation_id, source_id, fingerprint, measured_at, received_at,
                        utc_offset_seconds, weight_kg, body_fat_pct, impedance_ohms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        measurement.observation_id,
                        measurement.source_id,
                        measurement.fingerprint,
                        _encode_time(measurement.measured_at),
                        _encode_time(measurement.received_at),
                        measurement.utc_offset_seconds,
                        format(measurement.weight_kg, "f"),
                        format(measurement.body_fat_pct, "f"),
                        None
                        if measurement.impedance_ohms is None
                        else format(measurement.impedance_ohms, "f"),
                    ),
                )
            except sqlite3.IntegrityError:
                return False

            for point in measurement.points():
                connection.execute(
                    """
                    INSERT INTO delivery_points (
                        point_id, observation_id, metric, state, attempts, next_attempt_at, last_error
                    ) VALUES (?, ?, ?, 'pending', 0, ?, NULL)
                    """,
                    (point.point_id, point.observation_id, point.metric, _encode_time(measurement.received_at)),
                )
        return True

    def due(self, now: datetime) -> list[QueuedPoint]:
        """Return pending points in deterministic order without changing their state."""
        now = _normalise_time(now)
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT p.point_id, p.observation_id, p.metric, p.state, p.attempts,
                       p.next_attempt_at, o.measured_at, o.weight_kg, o.body_fat_pct,
                       o.utc_offset_seconds
                FROM delivery_points AS p
                JOIN observations AS o ON o.observation_id = p.observation_id
                WHERE p.state IN ('pending', 'retry_wait') AND p.next_attempt_at <= ?
                ORDER BY p.next_attempt_at, p.point_id
                """,
                (_encode_time(now),),
            ).fetchall()
        return [_queued_point_from_row(row) for row in rows]

    def mark_sent(self, point_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "UPDATE delivery_points SET state = 'sent', last_error = NULL WHERE point_id = ?",
                (point_id,),
            )

    def schedule_retry(
        self, point_id: str, *, attempts: int, next_attempt_at: datetime, error_category: str
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE delivery_points
                SET state = 'retry_wait', attempts = ?, next_attempt_at = ?, last_error = ?
                WHERE point_id = ?
                """,
                (attempts, _encode_time(next_attempt_at), error_category, point_id),
            )

    def mark_terminal(self, point_id: str, error_category: str) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE delivery_points
                SET state = 'failed_terminal', last_error = ?
                WHERE point_id = ?
                """,
                (error_category, point_id),
            )

    def state_for(self, point_id: str) -> tuple[str, int, str | None]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT state, attempts, last_error FROM delivery_points WHERE point_id = ?", (point_id,)
            ).fetchone()
        if row is None:
            raise KeyError(point_id)
        return str(row[0]), int(row[1]), None if row[2] is None else str(row[2])

    def _create_schema(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = DELETE;
                PRAGMA synchronous = FULL;
                CREATE TABLE IF NOT EXISTS observations (
                    observation_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL UNIQUE,
                    measured_at TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    utc_offset_seconds INTEGER NOT NULL DEFAULT 0,
                    weight_kg TEXT NOT NULL,
                    body_fat_pct TEXT NOT NULL,
                    impedance_ohms TEXT
                );
                CREATE TABLE IF NOT EXISTS delivery_points (
                    point_id TEXT PRIMARY KEY,
                    observation_id TEXT NOT NULL REFERENCES observations(observation_id),
                    metric TEXT NOT NULL CHECK(metric IN ('weight', 'body-fat')),
                    state TEXT NOT NULL CHECK(state IN ('pending', 'retry_wait', 'sent', 'failed_terminal')),
                    attempts INTEGER NOT NULL,
                    next_attempt_at TEXT NOT NULL,
                    last_error TEXT
                );
                CREATE INDEX IF NOT EXISTS delivery_points_due
                    ON delivery_points(state, next_attempt_at);
                """
            )
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(observations)")}
            if "utc_offset_seconds" not in columns:
                connection.execute(
                    "ALTER TABLE observations ADD COLUMN utc_offset_seconds INTEGER NOT NULL DEFAULT 0"
                )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self._path)
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def _queued_point_from_row(row: tuple[object, ...]) -> QueuedPoint:
    metric = str(row[2])
    value = Decimal(str(row[7] if metric == "weight" else row[8]))
    point = DeliveryPoint(
        point_id=str(row[0]),
        observation_id=str(row[1]),
        metric=metric,
        measured_at=_decode_time(str(row[6])),
        value=value,
        utc_offset_seconds=int(row[9]),
    )
    return QueuedPoint(
        point=point,
        state=str(row[3]),
        attempts=int(row[4]),
        next_attempt_at=_decode_time(str(row[5])),
    )


def _normalise_time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("queue timestamps must include a timezone")
    return value.astimezone(UTC)


def _encode_time(value: datetime) -> str:
    return _normalise_time(value).isoformat()


def _decode_time(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)
