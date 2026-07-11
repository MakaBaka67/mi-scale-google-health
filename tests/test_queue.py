from datetime import timedelta
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from custom_components.mi_scale_google_health.core.queue import PersistentQueue

from .helpers import MEASURED_AT, measurement


class QueueTests(unittest.TestCase):
    def test_queue_persists_per_metric_state_across_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "data" / "queue.sqlite3"
            queue = PersistentQueue(path)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)
            self.assertFalse(path.with_name(f"{path.name}-wal").exists())
            item = measurement(utc_offset_seconds=7200)
            self.assertTrue(queue.enqueue(item))
            self.assertFalse(queue.enqueue(measurement(observation_id="b" * 32)))

            weight, body_fat = item.points()
            queue.mark_sent(weight.point_id)
            reopened = PersistentQueue(path)

            self.assertEqual(reopened.state_for(weight.point_id), ("sent", 0, None))
            self.assertEqual(reopened.state_for(body_fat.point_id), ("pending", 0, None))
            due = reopened.due(MEASURED_AT + timedelta(seconds=1))
            self.assertEqual([queued.point.point_id for queued in due], [body_fat.point_id])
            self.assertEqual(due[0].point.utc_offset_seconds, 7200)

    def test_migrates_an_existing_queue_schema_without_offset(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "legacy.sqlite3"
            with sqlite3.connect(path) as connection:
                connection.executescript(
                    """
                    CREATE TABLE observations (
                        observation_id TEXT PRIMARY KEY,
                        source_id TEXT NOT NULL,
                        fingerprint TEXT NOT NULL UNIQUE,
                        measured_at TEXT NOT NULL,
                        received_at TEXT NOT NULL,
                        weight_kg TEXT NOT NULL,
                        body_fat_pct TEXT NOT NULL,
                        impedance_ohms TEXT
                    );
                    CREATE TABLE delivery_points (
                        point_id TEXT PRIMARY KEY,
                        observation_id TEXT NOT NULL,
                        metric TEXT NOT NULL,
                        state TEXT NOT NULL,
                        attempts INTEGER NOT NULL,
                        next_attempt_at TEXT NOT NULL,
                        last_error TEXT
                    );
                    """
                )

            PersistentQueue(path)

            with sqlite3.connect(path) as connection:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(observations)")}
            self.assertIn("utc_offset_seconds", columns)
