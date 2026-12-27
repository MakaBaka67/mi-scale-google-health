"""Optional Home Assistant passive BLE adapter for Mi Body Composition Scale 2."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import (
    BLE_STABILIZED_AUTO_RESET_SECONDS,
    BLE_STORAGE_VERSION,
    STORAGE_PREFIX,
)
from .core.ble_scale import (
    SERVICE_SCALE2_UUID,
    ScaleRtcTimestamp,
    ScaleV2SessionTracker,
    ScaleV2Update,
    normalize_ble_address,
    parse_rtc_timestamp,
    parse_scale_v2_payload,
)

_LOGGER = logging.getLogger(__name__)

type UpdateListener = Callable[[ScaleV2Update | None], None]


class BleScaleReceiver:
    """Passively listens to 0x181B advertisements and publishes clean scale readings."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        address: str,
        *,
        auto_reset_seconds: int = BLE_STABILIZED_AUTO_RESET_SECONDS,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._address = normalize_ble_address(address)
        self._auto_reset_seconds = auto_reset_seconds
        self._store: Store[dict[str, Any]] = Store(
            hass,
            BLE_STORAGE_VERSION,
            f"{STORAGE_PREFIX}{entry_id}.ble_rtc",
            private=True,
        )
        self._tracker = ScaleV2SessionTracker()
        self._unsubscribe_ble: Callable[[], None] | None = None
        self._cancel_auto_reset: Callable[[], None] | None = None

        # Ordered listener groups so mass and impedance always write before stabilized.
        self._measurement_listeners: list[UpdateListener] = []
        self._stabilized_listeners: list[UpdateListener] = []

        self.mass_kg: float | None = None
        self.impedance_ohm: int | None = None
        self.non_stabilized_mass_kg: float | None = None
        self.stabilized: bool = False

    @property
    def entry_id(self) -> str:
        return self._entry_id

    @property
    def is_listening(self) -> bool:
        return self._unsubscribe_ble is not None

    def register_measurement_listener(self, listener: UpdateListener) -> Callable[[], None]:
        """Register a listener notified before the stabilized binary sensor."""
        self._measurement_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._measurement_listeners:
                self._measurement_listeners.remove(listener)

        return _remove

    def register_stabilized_listener(self, listener: UpdateListener) -> Callable[[], None]:
        """Register a listener notified after mass and impedance updates."""
        self._stabilized_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._stabilized_listeners:
                self._stabilized_listeners.remove(listener)

        return _remove

    async def async_start(self) -> bool:
        """Load persisted RTC baseline and subscribe passively to Home Assistant Bluetooth."""
        stored = await self._store.async_load()
        initial_rtc = parse_rtc_timestamp(
            stored.get("last_rtc") if isinstance(stored, dict) else None
        )
        self._tracker = ScaleV2SessionTracker(initial_last_rtc=initial_rtc)
        _LOGGER.debug(
            "Optional BLE scale receiver initialized: persisted_rtc=%s",
            initial_rtc is not None,
        )

        try:
            from homeassistant.components import bluetooth
            from homeassistant.components.bluetooth import (
                BluetoothCallbackMatcher,
                BluetoothScanningMode,
            )
        except ImportError:
            _LOGGER.warning(
                "Optional BLE scale receiver disabled: Home Assistant Bluetooth is unavailable"
            )
            return False

        try:
            self._unsubscribe_ble = bluetooth.async_register_callback(
                self._hass,
                self._async_handle_advertisement,
                BluetoothCallbackMatcher(
                    address=self._address,
                    connectable=False,
                ),
                BluetoothScanningMode.PASSIVE,
            )
        except Exception as error:
            _LOGGER.warning(
                "Optional BLE scale receiver failed to register callback: error_type=%s",
                type(error).__name__,
            )
            return False

        _LOGGER.debug("Optional BLE scale receiver registered passive Bluetooth callback")
        return True

    @callback
    def async_stop(self) -> None:
        """Unregister Bluetooth callback and cancel any pending auto-reset timer."""
        self._cancel_stabilized_auto_reset()
        if self._unsubscribe_ble is not None:
            self._unsubscribe_ble()
            self._unsubscribe_ble = None
            _LOGGER.debug("Optional BLE scale receiver unregistered Bluetooth callback")

    @callback
    def _cancel_stabilized_auto_reset(self) -> None:
        if self._cancel_auto_reset is not None:
            self._cancel_auto_reset()
            self._cancel_auto_reset = None

    @callback
    def _auto_reset_stabilized(self, _now: datetime) -> None:
        self._cancel_auto_reset = None
        if not self.stabilized:
            return
        self.stabilized = False
        _LOGGER.debug("Optional BLE scale receiver reset stabilized state after recovery window")
        for listener in list(self._stabilized_listeners):
            listener(None)

    @callback
    def _async_handle_advertisement(self, service_info: Any, _change: Any) -> None:
        """Process a passive Bluetooth advertisement if it contains 0x181B service data."""
        service_data = getattr(service_info, "service_data", None)
        if not isinstance(service_data, dict):
            return
        payload = service_data.get(SERVICE_SCALE2_UUID)
        if not isinstance(payload, (bytes, bytearray)):
            return
        self.process_payload(bytes(payload))

    @callback
    def process_payload(self, payload: bytes) -> ScaleV2Update | None:
        """Parse and apply one raw 0x181B payload bytes object."""
        frame = parse_scale_v2_payload(payload)
        if frame is None:
            _LOGGER.debug(
                "Optional BLE scale receiver ignored invalid payload: length=%d",
                len(payload),
            )
            return None

        update = self._tracker.process_frame(frame)
        self._cancel_stabilized_auto_reset()

        self.non_stabilized_mass_kg = update.non_stabilized_mass_kg
        if update.mass_kg is not None:
            self.mass_kg = update.mass_kg
        if update.impedance_ohm is not None:
            self.impedance_ohm = update.impedance_ohm
        self.stabilized = update.stabilized

        if update.should_auto_reset_stabilized and self._auto_reset_seconds > 0:
            self._cancel_auto_reset = async_call_later(
                self._hass,
                self._auto_reset_seconds,
                self._auto_reset_stabilized,
            )

        if update.persist_rtc_timestamp is not None:
            self._schedule_persist_rtc(update.persist_rtc_timestamp)

        _LOGGER.debug(
            "BLE scale frame processed: frame_kind=%s decision=%s has_impedance=%s "
            "stabilized=%s auto_reset_scheduled=%s",
            update.frame_kind,
            update.decision,
            update.has_valid_impedance,
            update.stabilized,
            update.should_auto_reset_stabilized,
        )

        # Notify measurement sensors before stabilized so downstream consumers
        # (such as BodyMiScale) see fresh weight and impedance on OFF->ON.
        for listener in list(self._measurement_listeners):
            listener(update)
        for listener in list(self._stabilized_listeners):
            listener(update)

        return update

    @callback
    def _schedule_persist_rtc(self, timestamp: ScaleRtcTimestamp) -> None:
        """Persist only the scale's internal RTC tuple (no measurement values)."""
        self._hass.async_create_task(self._store.async_save({"last_rtc": list(timestamp)}))
