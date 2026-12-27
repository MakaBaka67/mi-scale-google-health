"""Optional sensor platform for the passive Mi Scale 2 (0x181B) BLE receiver."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MiScaleGoogleHealthConfigEntry, RuntimeData
from .ble_receiver import BleScaleReceiver
from .const import DOMAIN
from .core.ble_scale import ScaleV2Update


def _ble_device_info(entry_id: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry_id}_ble_scale")},
        name="Mi Scale 2 BLE Receiver",
        manufacturer="Xiaomi",
        model="XMTZC02HM/XMTZC05HM/NUN4049CN",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiScaleGoogleHealthConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up optional BLE scale sensors when the passive receiver is enabled."""
    runtime: RuntimeData | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is None or runtime.ble_receiver is None:
        return
    receiver = runtime.ble_receiver
    async_add_entities(
        [
            BleScaleMassSensor(receiver),
            BleScaleImpedanceSensor(receiver),
            BleScaleNonStabilizedMassSensor(receiver),
        ]
    )


class _BaseBleScaleSensor(SensorEntity):
    """Shared setup for optional BLE scale receiver sensors."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, receiver: BleScaleReceiver, *, unique_suffix: str) -> None:
        self._receiver = receiver
        self._attr_unique_id = f"{receiver.entry_id}_ble_{unique_suffix}"
        self._attr_device_info = _ble_device_info(receiver.entry_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._receiver.register_measurement_listener(self._handle_ble_update)
        )

    @callback
    def _handle_ble_update(self, update: ScaleV2Update | None) -> None:
        if update is not None and self._should_write(update):
            self.async_write_ha_state()

    def _should_write(self, update: ScaleV2Update) -> bool:
        raise NotImplementedError


class BleScaleMassSensor(_BaseBleScaleSensor):
    """Finalized mass reported by the optional passive BLE receiver."""

    _attr_translation_key = "ble_mass"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.KILOGRAMS

    def __init__(self, receiver: BleScaleReceiver) -> None:
        super().__init__(receiver, unique_suffix="mass")

    @property
    def native_value(self) -> float | None:
        return self._receiver.mass_kg

    def _should_write(self, update: ScaleV2Update) -> bool:
        return update.mass_kg is not None


class BleScaleImpedanceSensor(_BaseBleScaleSensor):
    """Finalized impedance reported by the optional passive BLE receiver."""

    _attr_translation_key = "ble_impedance"
    _attr_icon = "mdi:omega"
    _attr_native_unit_of_measurement = "Ω"

    def __init__(self, receiver: BleScaleReceiver) -> None:
        super().__init__(receiver, unique_suffix="impedance")

    @property
    def native_value(self) -> int | None:
        return self._receiver.impedance_ohm

    def _should_write(self, update: ScaleV2Update) -> bool:
        return update.impedance_ohm is not None


class BleScaleNonStabilizedMassSensor(_BaseBleScaleSensor):
    """Diagnostic non-stabilized mass for comparing live BLE reception."""

    _attr_translation_key = "ble_mass_non_stabilized"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.KILOGRAMS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, receiver: BleScaleReceiver) -> None:
        super().__init__(receiver, unique_suffix="mass_non_stabilized")

    @property
    def native_value(self) -> float | None:
        return self._receiver.non_stabilized_mass_kg

    def _should_write(self, _update: ScaleV2Update) -> bool:
        return True
