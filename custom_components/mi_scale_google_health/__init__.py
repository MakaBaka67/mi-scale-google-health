"""Home Assistant adapter for the local Mi Scale measurement queue."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from asyncio import Lock
import logging
import os
from pathlib import Path
import secrets
from typing import Awaitable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.config_entry_oauth2_flow import (
    ImplementationUnavailableError,
    OAuth2Session,
    async_get_config_entry_implementation,
)
from homeassistant.util import dt as dt_util

from .const import CONF_BODY_FAT_ENTITY_ID, CONF_WEIGHT_ENTITY_ID, DOMAIN, STORAGE_PREFIX
from .core.async_delivery import AsyncDeliveryWorker
from .core.domain import MeasurementValidationError, create_measurement
from .core.queue import PersistentQueue
from .home_assistant_oauth import HomeAssistantGoogleHealthTransport


_LOGGER = logging.getLogger(__name__)
_PAIRING_WINDOW = timedelta(seconds=30)


type MiScaleGoogleHealthConfigEntry = ConfigEntry


@dataclass(slots=True)
class PendingWeight:
    value: str
    unit: str
    measured_at: datetime
    received_at: datetime


class MeasurementBridge:
    """Joins configured entity changes and persists only fresh complete measurements."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: MiScaleGoogleHealthConfigEntry,
        queue: PersistentQueue,
        fingerprint_key: bytes,
        delivery_trigger: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._queue = queue
        self._fingerprint_key = fingerprint_key
        self._delivery_trigger = delivery_trigger
        self._pending_weight: PendingWeight | None = None

    @property
    def weight_entity_id(self) -> str:
        return self._entry.data[CONF_WEIGHT_ENTITY_ID]

    @property
    def body_fat_entity_id(self) -> str:
        return self._entry.data[CONF_BODY_FAT_ENTITY_ID]

    async def async_handle_weight_event(self, event: Event) -> None:
        new_state: State | None = event.data.get("new_state")
        if not _is_numeric_state(new_state):
            _LOGGER.debug("Weight listener ignored a missing or non-numeric state")
            return
        assert new_state is not None
        unit = str(new_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, "kg")).lower()
        self._pending_weight = PendingWeight(
            value=new_state.state,
            unit=unit,
            measured_at=new_state.last_updated,
            received_at=event.time_fired,
        )
        _LOGGER.debug("Weight listener stored a pending measurement")
        body_fat = self._hass.states.get(self.body_fat_entity_id)
        if body_fat is None:
            _LOGGER.debug("Weight listener found no current body-fat state")
        elif body_fat.last_updated >= new_state.last_updated:
            _LOGGER.debug("Weight listener found a body-fat state fresh enough to correlate")
            await self.async_handle_body_fat_state(body_fat)
        else:
            _LOGGER.debug("Weight listener found a body-fat state older than pending weight")

    async def async_handle_body_fat_event(self, event: Event) -> None:
        new_state: State | None = event.data.get("new_state")
        if new_state is None:
            _LOGGER.debug("Body-fat listener ignored a missing state")
            return
        _LOGGER.debug("Body-fat listener received a state change")
        await self.async_handle_body_fat_state(new_state)

    async def async_handle_body_fat_state(self, body_fat: State) -> None:
        pending = self._pending_weight
        if pending is None:
            _LOGGER.debug("Body-fat state ignored because no weight is pending")
            return
        if body_fat.last_updated < pending.measured_at:
            _LOGGER.debug("Body-fat state ignored because it predates pending weight")
            return
        if body_fat.last_updated - pending.measured_at > _PAIRING_WINDOW:
            _LOGGER.debug("Body-fat state ignored because pending weight expired")
            self._pending_weight = None
            return
        if not _is_numeric_state(body_fat):
            _LOGGER.debug("Body-fat state ignored because it is missing or non-numeric")
            return
        unit = str(body_fat.attributes.get(ATTR_UNIT_OF_MEASUREMENT, "%"))
        if unit not in ("", "%"):
            _LOGGER.warning("Rejected a body-fat state with an unsupported unit")
            self._pending_weight = None
            return
        self._pending_weight = None
        try:
            measurement = create_measurement(
                source_id=self._entry.entry_id,
                measured_at=pending.measured_at,
                received_at=pending.received_at,
                weight=pending.value,
                weight_unit=pending.unit,
                body_fat_pct=body_fat.state,
                impedance_ohms=None,
                fingerprint_key=self._fingerprint_key,
                utc_offset_seconds=_utc_offset_seconds(
                    pending.measured_at, self._hass.config.time_zone
                ),
            )
        except MeasurementValidationError:
            _LOGGER.warning("Rejected an invalid scale measurement")
            return
        accepted = await self._hass.async_add_executor_job(self._queue.enqueue, measurement)
        if not accepted:
            _LOGGER.debug("Measurement was deduplicated by the persistent queue")
            return
        _LOGGER.debug("Measurement was accepted by the persistent queue as two delivery points")
        if self._delivery_trigger is not None:
            _LOGGER.debug("Triggering immediate delivery after queue acceptance")
            await self._delivery_trigger()


@dataclass(slots=True)
class RuntimeData:
    bridge: MeasurementBridge
    delivery_worker: AsyncDeliveryWorker | None
    unsubscribers: tuple[Callable[[], None], ...]


async def async_setup_entry(hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry) -> bool:
    """Set up local capture and the optional OAuth-backed delivery worker."""
    _LOGGER.debug("Setting up Mi Scale Google Health entry")
    storage_dir = Path(hass.config.path(".storage"))
    queue_path = storage_dir / f"{STORAGE_PREFIX}{entry.entry_id}.sqlite3"
    key_path = storage_dir / f"{STORAGE_PREFIX}{entry.entry_id}.key"
    fingerprint_key = await hass.async_add_executor_job(_load_or_create_key, key_path)
    queue = await hass.async_add_executor_job(PersistentQueue, queue_path)
    delivery_worker = await _async_create_delivery_worker(hass, entry, queue)
    delivery_lock = Lock()

    async def _async_run_delivery() -> None:
        if delivery_worker is None:
            _LOGGER.debug("Delivery cycle skipped because OAuth delivery is unavailable")
            return
        async with delivery_lock:
            _LOGGER.debug("Delivery cycle started")
            result = await delivery_worker.async_process_due(datetime.now(UTC))
            _LOGGER.debug(
                "Delivery cycle completed: sent=%d retried=%d terminal=%d reauth_required=%d",
                result.sent,
                result.retried,
                result.terminal,
                result.reauth_required,
            )
            if result.reauth_required:
                _LOGGER.debug("Requesting Home Assistant OAuth reauthentication")
                entry.async_start_reauth_if_available(hass)

    bridge = MeasurementBridge(hass, entry, queue, fingerprint_key, _async_run_delivery)

    @callback
    def _weight_listener(event: Event) -> None:
        hass.async_create_task(bridge.async_handle_weight_event(event))

    @callback
    def _body_fat_listener(event: Event) -> None:
        hass.async_create_task(bridge.async_handle_body_fat_event(event))

    unsubscribers: list[Callable[[], None]] = [
        async_track_state_change_event(hass, bridge.weight_entity_id, _weight_listener),
        async_track_state_change_event(hass, bridge.body_fat_entity_id, _body_fat_listener),
    ]
    _LOGGER.debug("Registered weight and body-fat state listeners")
    if delivery_worker is not None:
        @callback
        def _delivery_timer(_now: datetime) -> None:
            _LOGGER.debug("Periodic delivery timer fired")
            hass.async_create_task(_async_run_delivery())

        unsubscribers.append(async_track_time_interval(hass, _delivery_timer, timedelta(minutes=1)))
        hass.async_create_task(_async_run_delivery())

    runtime = RuntimeData(
        bridge=bridge,
        delivery_worker=delivery_worker,
        unsubscribers=tuple(unsubscribers),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime
    _LOGGER.debug("Mi Scale Google Health entry setup completed")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry) -> bool:
    """Unload listeners without deleting queued data or local secrets."""
    runtime: RuntimeData | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if runtime is not None:
        for unsubscribe in runtime.unsubscribers:
            unsubscribe()
    _LOGGER.debug("Mi Scale Google Health entry unloaded")
    return True


def _is_numeric_state(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)


def _utc_offset_seconds(measured_at: datetime, time_zone: str) -> int:
    """Preserve the configured local UTC offset at the original measurement instant."""
    zone = dt_util.get_time_zone(time_zone)
    if zone is None:
        return 0
    offset = measured_at.astimezone(zone).utcoffset()
    return 0 if offset is None else int(offset.total_seconds())


def _load_or_create_key(path: Path) -> bytes:
    """Persist the HMAC key next to the queue with restrictive filesystem permissions."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    try:
        key = path.read_bytes()
    except FileNotFoundError:
        key = secrets.token_bytes(32)
        try:
            with path.open("xb") as file:
                os.chmod(path, 0o600)
                file.write(key)
        except FileExistsError:
            key = path.read_bytes()
    if len(key) < 32:
        raise ValueError("invalid local fingerprint key")
    os.chmod(path, 0o600)
    return key


async def _async_create_delivery_worker(
    hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry, queue: PersistentQueue
) -> AsyncDeliveryWorker | None:
    """Create delivery only for a Home Assistant-managed OAuth config entry."""
    if "auth_implementation" not in entry.data and "token" not in entry.data:
        _LOGGER.debug("OAuth delivery is not configured for this entry")
        return None
    if "auth_implementation" not in entry.data or "token" not in entry.data:
        _LOGGER.debug("OAuth delivery configuration is incomplete")
        raise ConfigEntryAuthFailed("OAuth configuration is incomplete")
    try:
        _LOGGER.debug("Resolving Home Assistant OAuth implementation")
        implementation = await async_get_config_entry_implementation(hass, entry)
    except ImplementationUnavailableError as error:
        _LOGGER.debug("Home Assistant OAuth implementation is temporarily unavailable")
        raise ConfigEntryNotReady("OAuth implementation is temporarily unavailable") from error
    except ValueError as error:
        _LOGGER.debug("Home Assistant OAuth implementation is unavailable")
        raise ConfigEntryAuthFailed("OAuth implementation is unavailable") from error
    session = OAuth2Session(hass, entry, implementation)
    _LOGGER.debug("OAuth delivery worker initialized")
    return AsyncDeliveryWorker(
        queue,
        HomeAssistantGoogleHealthTransport(session),
        executor=hass.async_add_executor_job,
    )
