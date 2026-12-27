"""Optional binary sensor platform for the passive Mi Scale 2 (0x181B) BLE receiver."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MiScaleGoogleHealthConfigEntry, RuntimeData
from .ble_receiver import BleScaleReceiver
from .const import DOMAIN
from .core.ble_scale import ScaleV2Update


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiScaleGoogleHealthConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up optional BLE stabilized binary sensor when enabled."""
    runtime: RuntimeData | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is None or runtime.ble_receiver is None:
        return
    async_add_entities([BleScaleStabilizedBinarySensor(runtime.ble_receiver)])


class BleScaleStabilizedBinarySensor(BinarySensorEntity):
    """Indicates when a finalized Mi Scale 2 reading has been captured."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "ble_stabilized"
    _attr_icon = "mdi:scale-balance"

    def __init__(self, receiver: BleScaleReceiver) -> None:
        self._receiver = receiver
        self._attr_unique_id = f"{receiver.entry_id}_ble_stabilized"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{receiver.entry_id}_ble_scale")},
            name="Mi Scale 2 BLE Receiver",
            manufacturer="Xiaomi",
            model="XMTZC02HM/XMTZC05HM/NUN4049CN",
        )

    @property
    def is_on(self) -> bool:
        return self._receiver.stabilized

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._receiver.register_stabilized_listener(self._handle_ble_update)
        )

    @callback
    def _handle_ble_update(self, _update: ScaleV2Update | None) -> None:
        self.async_write_ha_state()
