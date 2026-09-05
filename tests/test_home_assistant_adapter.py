import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant, State

from custom_components.mi_scale_google_health import (
    PendingWeight,
    _utc_offset_seconds,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.mi_scale_google_health.const import (
    CONF_BODY_FAT_ENTITY_ID,
    CONF_WEIGHT_ENTITY_ID,
    DOMAIN,
    STORAGE_PREFIX,
)


class HomeAssistantAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.hass = HomeAssistant(self._temporary_directory.name)
        await self.hass.async_start()
        self.entry = ConfigEntry(
            data={
                CONF_WEIGHT_ENTITY_ID: "sensor.scale_weight",
                CONF_BODY_FAT_ENTITY_ID: "sensor.scale_body_fat",
            },
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            entry_id="test-entry",
            minor_version=1,
            options={},
            pref_disable_new_entities=False,
            pref_disable_polling=False,
            source=SOURCE_USER,
            subentries_data=None,
            title="Test scale",
            unique_id="test-scale",
            version=1,
        )
        await async_setup_entry(self.hass, self.entry)

    async def asyncTearDown(self) -> None:
        await async_unload_entry(self.hass, self.entry)
        await self.hass.async_stop(force=True)
        self._temporary_directory.cleanup()

    async def test_queues_weight_only_after_a_fresh_body_fat_state(self) -> None:
        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            self.hass.states.async_set("sensor.scale_weight", "76.4", {"unit_of_measurement": "kg"})
            weight_state = self.hass.states.get("sensor.scale_weight")
            assert weight_state is not None
            await self.hass.async_block_till_done()

            runtime = self.hass.data[DOMAIN][self.entry.entry_id]
            self.assertEqual(runtime.bridge._queue.due(datetime.now(UTC)), [])

            self.hass.states.async_set(
                "sensor.scale_body_fat",
                "18.2",
                {"unit_of_measurement": "%"},
            )
            await self.hass.async_block_till_done()

        queued = runtime.bridge._queue.due(datetime.now(UTC))
        self.assertEqual({item.point.metric for item in queued}, {"weight", "body-fat"})
        self.assertEqual({item.point.measured_at for item in queued}, {weight_state.last_updated})

        output = "\n".join(logs.output)
        self.assertIn("reason=body_fat_missing", output)
        self.assertIn("Measurement was accepted by the persistent queue", output)
        self.assertIn("entity_id=sensor.scale_body_fat", output)
        self.assertIn("state='18.2'", output)
        self.assertIn("entity_id=sensor.scale_weight", output)
        self.assertIn("state='76.4'", output)
        self.assertIn("event_time=", output)
        self.assertIn("Canonical measurement created: weight_kg=Decimal('76.400')", output)
        self.assertIn("body_fat_pct=Decimal('18.20')", output)

        key_path = Path(
            self.hass.config.path(".storage", f"{STORAGE_PREFIX}{self.entry.entry_id}.key")
        )
        self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

    async def test_logs_when_weight_has_only_a_stale_body_fat_snapshot(self) -> None:
        stale_at = datetime.now(UTC) - timedelta(seconds=31)
        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            self.hass.states.async_set(
                "sensor.scale_body_fat",
                "18.1",
                {"unit_of_measurement": "%"},
                timestamp=stale_at.timestamp(),
            )
            await self.hass.async_block_till_done()

            self.hass.states.async_set(
                "sensor.scale_weight",
                "76.4",
                {"unit_of_measurement": "kg"},
            )
            await self.hass.async_block_till_done()

        output = "\n".join(logs.output)
        self.assertIn("Weight event received", output)
        self.assertIn("value_kind=numeric", output)
        self.assertIn("freshness=before_pending_weight", output)
        self.assertIn("reason=body_fat_outside_pairing_window", output)
        self.assertIn("entity_id=sensor.scale_body_fat", output)
        self.assertIn("state='18.1'", output)
        self.assertIn("entity_id=sensor.scale_weight", output)
        self.assertIn("state='76.4'", output)
        self.assertIn("event_time=", output)

    async def test_queues_when_body_fat_is_reported_with_the_same_value(self) -> None:
        stale_at = datetime.now(UTC) - timedelta(minutes=2)
        self.hass.states.async_set(
            "sensor.scale_body_fat",
            "18.2",
            {"unit_of_measurement": "%"},
            timestamp=stale_at.timestamp(),
        )
        await self.hass.async_block_till_done()

        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            self.hass.states.async_set(
                "sensor.scale_weight",
                "76.4",
                {"unit_of_measurement": "kg"},
            )
            weight_state = self.hass.states.get("sensor.scale_weight")
            assert weight_state is not None
            await self.hass.async_block_till_done()

            self.hass.states.async_set(
                "sensor.scale_body_fat",
                "18.2",
                {"unit_of_measurement": "%"},
            )
            await self.hass.async_block_till_done()

        runtime = self.hass.data[DOMAIN][self.entry.entry_id]
        queued = runtime.bridge._queue.due(datetime.now(UTC))
        self.assertEqual({item.point.metric for item in queued}, {"weight", "body-fat"})
        self.assertEqual({item.point.measured_at for item in queued}, {weight_state.last_reported})
        output = "\n".join(logs.output)
        self.assertIn("event_type=state_reported", output)
        self.assertIn("source=state_reported correlation=accepted", output)

    async def test_queues_when_recent_body_fat_report_precedes_weight(self) -> None:
        self.hass.states.async_set(
            "sensor.scale_body_fat",
            "18.2",
            {"unit_of_measurement": "%"},
        )
        body_fat_state = self.hass.states.get("sensor.scale_body_fat")
        assert body_fat_state is not None
        await self.hass.async_block_till_done()

        self.hass.states.async_set(
            "sensor.scale_weight",
            "76.4",
            {"unit_of_measurement": "kg"},
        )
        await self.hass.async_block_till_done()

        runtime = self.hass.data[DOMAIN][self.entry.entry_id]
        queued = runtime.bridge._queue.due(datetime.now(UTC))
        self.assertEqual({item.point.metric for item in queued}, {"weight", "body-fat"})
        self.assertIsNone(runtime.bridge._pending_weight)
        self.assertIsNone(runtime.bridge._pending_weight_expiry)

    async def test_queues_when_weight_and_body_fat_are_both_reported_again(self) -> None:
        runtime = self.hass.data[DOMAIN][self.entry.entry_id]
        stale_at = datetime.now(UTC) - timedelta(minutes=2)
        self.hass.states.async_set(
            "sensor.scale_weight",
            "76.4",
            {"unit_of_measurement": "kg"},
            timestamp=stale_at.timestamp(),
        )
        await self.hass.async_block_till_done()
        runtime.bridge._clear_pending_weight()
        self.hass.states.async_set(
            "sensor.scale_body_fat",
            "18.2",
            {"unit_of_measurement": "%"},
            timestamp=(stale_at + timedelta(seconds=1)).timestamp(),
        )
        await self.hass.async_block_till_done()

        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            self.hass.states.async_set(
                "sensor.scale_weight",
                "76.4",
                {"unit_of_measurement": "kg"},
            )
            await self.hass.async_block_till_done()
            weight_state = self.hass.states.get("sensor.scale_weight")
            assert weight_state is not None

            self.hass.states.async_set(
                "sensor.scale_body_fat",
                "18.2",
                {"unit_of_measurement": "%"},
            )
            await self.hass.async_block_till_done()

        queued = runtime.bridge._queue.due(datetime.now(UTC))
        self.assertEqual({item.point.metric for item in queued}, {"weight", "body-fat"})
        self.assertEqual({item.point.measured_at for item in queued}, {weight_state.last_reported})
        self.assertGreaterEqual("\n".join(logs.output).count("event_type=state_reported"), 2)

    async def test_drops_body_fat_after_the_pending_weight_window(self) -> None:
        runtime = self.hass.data[DOMAIN][self.entry.entry_id]
        observed_at = datetime.now(UTC)
        runtime.bridge._pending_weight = PendingWeight(
            value="76.4",
            unit="kg",
            measured_at=observed_at - timedelta(seconds=31),
            received_at=observed_at - timedelta(seconds=31),
        )
        late_body_fat = State(
            "sensor.scale_body_fat",
            "18.2",
            {"unit_of_measurement": "%"},
            last_updated=observed_at,
        )

        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            await runtime.bridge.async_handle_body_fat_state(late_body_fat)

        self.assertIsNone(runtime.bridge._pending_weight)
        self.assertEqual(runtime.bridge._queue.due(datetime.now(UTC)), [])
        self.assertIn("outside the pairing window", "\n".join(logs.output))

    async def test_pending_weight_expires_without_another_source_event(self) -> None:
        runtime = self.hass.data[DOMAIN][self.entry.entry_id]
        self.hass.states.async_set(
            "sensor.scale_weight",
            "76.4",
            {"unit_of_measurement": "kg"},
        )
        await self.hass.async_block_till_done()
        self.assertIsNotNone(runtime.bridge._pending_weight)
        self.assertIsNotNone(runtime.bridge._pending_weight_expiry)
        runtime.bridge._cancel_pending_weight_expiry()

        with self.assertLogs("custom_components.mi_scale_google_health", level="DEBUG") as logs:
            runtime.bridge._expire_pending_weight(datetime.now(UTC) + timedelta(seconds=30))

        self.assertIsNone(runtime.bridge._pending_weight)
        self.assertIn("reason=pairing_window_elapsed", "\n".join(logs.output))

    def test_uses_the_configured_timezone_at_the_measurement_instant(self) -> None:
        self.assertEqual(
            _utc_offset_seconds(datetime(2026, 7, 11, 14, 58, tzinfo=UTC), "Europe/Madrid"),
            7200,
        )
        self.assertEqual(
            _utc_offset_seconds(datetime(2026, 1, 11, 14, 58, tzinfo=UTC), "Europe/Madrid"),
            3600,
        )
