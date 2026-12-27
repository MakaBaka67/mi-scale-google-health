"""Home Assistant adapter for the local Mi Scale measurement queue."""

from __future__ import annotations

import logging
import os
import secrets
from asyncio import Lock
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import CoreState, Event, HomeAssistant, State, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.config_entry_oauth2_flow import (
    ImplementationUnavailableError,
    OAuth2Session,
    async_get_config_entry_implementation,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .ble_receiver import BleScaleReceiver
from .const import (
    CONF_BLE_ENABLED,
    CONF_BLE_SCALE_ADDRESS,
    CONF_BODY_FAT_ENTITY_ID,
    CONF_WEIGHT_ENTITY_ID,
    DOMAIN,
    STORAGE_PREFIX,
)
from .core.async_delivery import AsyncDeliveryWorker
from .core.ble_scale import normalize_ble_address
from .core.domain import CanonicalMeasurement, MeasurementValidationError, create_measurement
from .core.queue import PersistentQueue
from .home_assistant_oauth import HomeAssistantGoogleHealthTransport

_LOGGER = logging.getLogger(__name__)
_PAIRING_WINDOW = timedelta(seconds=30)
_BLE_PLATFORMS: tuple[Platform, ...] = (Platform.SENSOR, Platform.BINARY_SENSOR)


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
        self._pending_weight_expiry: Callable[[], None] | None = None
        self._last_live_body_fat_at: datetime | None = None

    @property
    def weight_entity_id(self) -> str:
        return self._entry.data[CONF_WEIGHT_ENTITY_ID]

    @property
    def body_fat_entity_id(self) -> str:
        return self._entry.data[CONF_BODY_FAT_ENTITY_ID]

    def log_source_snapshot(self, *, reason: str) -> None:
        """Log source-state metadata, with values only during explicit debug logging."""
        weight = self._hass.states.get(self.weight_entity_id)
        body_fat = self._hass.states.get(self.body_fat_entity_id)
        freshness = _body_fat_freshness(body_fat, self._pending_weight)
        pending_freshness = _pending_weight_freshness(self._pending_weight)
        _LOGGER.debug(
            "Source state snapshot: reason=%s weight=%s body_fat=%s "
            "body_fat_freshness=%s pending_weight=%s pending_weight_freshness=%s",
            reason,
            _state_debug_summary(weight),
            _state_debug_summary(body_fat),
            freshness,
            self._pending_weight is not None,
            pending_freshness,
        )

    @callback
    def async_shutdown(self) -> None:
        """Cancel bridge-owned timers when the config entry unloads."""
        self._cancel_pending_weight_expiry()

    @callback
    def _cancel_pending_weight_expiry(self) -> None:
        """Cancel the active pending-weight expiry timer, if any."""
        if self._pending_weight_expiry is not None:
            self._pending_weight_expiry()
            self._pending_weight_expiry = None

    @callback
    def _expire_pending_weight(self, _now: datetime) -> None:
        """Discard an incomplete correlation when its 30-second window closes."""
        self._pending_weight_expiry = None
        if self._pending_weight is None:
            return
        self._pending_weight = None
        _LOGGER.debug(
            "Pending weight discarded by expiry timer: reason=pairing_window_elapsed "
            "window_seconds=%d",
            int(_PAIRING_WINDOW.total_seconds()),
        )

    @callback
    def _clear_pending_weight(self) -> None:
        """Clear a pending weight and cancel its expiry timer."""
        self._cancel_pending_weight_expiry()
        self._pending_weight = None

    async def async_handle_weight_event(self, event: Event) -> None:
        old_state: State | None = event.data.get("old_state")
        new_state: State | None = event.data.get("new_state")
        _LOGGER.debug(
            "Weight event received: event_type=%s old_state=%s new_state=%s "
            "event_time_relation=%s%s",
            event.event_type,
            _state_debug_summary(old_state),
            _state_debug_summary(new_state),
            _event_time_relation(event, new_state),
            _event_debug_suffix(event),
        )
        ignore_reason = _ignore_startup_or_restore_reason(self._hass, event, old_state)
        if ignore_reason is not None:
            _LOGGER.debug(
                "Weight event ignored: reason=%s event_type=%s",
                ignore_reason,
                event.event_type,
            )
            return
        if not _is_numeric_state(new_state):
            _LOGGER.debug(
                "Weight event ignored: reason=missing_or_unavailable new_state=%s",
                _state_value_kind(new_state),
            )
            return
        assert new_state is not None
        unit = str(new_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, "kg")).lower()
        replaced_pending = self._pending_weight is not None
        self._cancel_pending_weight_expiry()
        observed_at = _event_observed_at(event, new_state)
        self._pending_weight = PendingWeight(
            value=new_state.state,
            unit=unit,
            measured_at=observed_at,
            received_at=event.time_fired,
        )
        self._pending_weight_expiry = async_call_later(
            self._hass,
            _PAIRING_WINDOW,
            self._expire_pending_weight,
        )
        _LOGGER.debug(
            "Weight listener stored a pending measurement: state_kind=%s unit_kind=%s "
            "replaced_previous_pending=%s",
            _state_value_kind(new_state),
            _unit_kind(new_state),
            replaced_pending,
        )
        body_fat = self._hass.states.get(self.body_fat_entity_id)
        freshness = _body_fat_freshness(body_fat, self._pending_weight)
        _LOGGER.debug(
            "Weight/body-fat correlation candidate: body_fat=%s freshness=%s "
            "delta_seconds=%s",
            _state_debug_summary(body_fat),
            freshness,
            _body_fat_delta_seconds(body_fat, self._pending_weight),
        )
        if body_fat is None:
            _LOGGER.debug("Weight listener kept pending weight: reason=body_fat_missing")
        elif _body_fat_freshness(body_fat, self._pending_weight) == "within_window":
            body_fat_observed_at = _state_observed_at(body_fat)
            if self._last_live_body_fat_at != body_fat_observed_at:
                _LOGGER.debug(
                    "Weight listener kept pending weight: reason=body_fat_not_observed_live"
                )
            else:
                _LOGGER.debug(
                    "Weight listener found a recently reported body-fat state: "
                    "freshness=%s",
                    freshness,
                )
                await self.async_handle_body_fat_state(
                    body_fat,
                    observed_at=body_fat_observed_at,
                    source="weight_snapshot",
                )
        else:
            _LOGGER.debug(
                "Weight listener kept pending weight: reason=body_fat_outside_pairing_window"
            )

    async def async_handle_body_fat_event(self, event: Event) -> None:
        old_state: State | None = event.data.get("old_state")
        new_state: State | None = event.data.get("new_state")
        _LOGGER.debug(
            "Body-fat event received: event_type=%s old_state=%s new_state=%s "
            "event_time_relation=%s%s",
            event.event_type,
            _state_debug_summary(old_state),
            _state_debug_summary(new_state),
            _event_time_relation(event, new_state),
            _event_debug_suffix(event),
        )
        ignore_reason = _ignore_startup_or_restore_reason(self._hass, event, old_state)
        if ignore_reason is not None:
            _LOGGER.debug(
                "Body-fat event ignored: reason=%s event_type=%s",
                ignore_reason,
                event.event_type,
            )
            return
        if new_state is None:
            _LOGGER.debug("Body-fat event ignored: reason=missing_new_state")
            return
        observed_at = _event_observed_at(event, new_state)
        if _is_numeric_state(new_state):
            self._last_live_body_fat_at = observed_at
        await self.async_handle_body_fat_state(
            new_state,
            observed_at=observed_at,
            source=event.event_type,
        )

    async def async_handle_body_fat_state(
        self,
        body_fat: State,
        *,
        observed_at: datetime | None = None,
        source: str = "event",
    ) -> None:
        if observed_at is None:
            observed_at = _state_observed_at(body_fat)
        pending = self._pending_weight
        freshness = _body_fat_freshness(body_fat, pending, observed_at)
        pending_freshness = _pending_weight_freshness(pending)
        _LOGGER.debug(
            "Body-fat candidate evaluated: source=%s pending_weight=%s "
            "pending_weight_freshness=%s body_fat=%s freshness=%s delta_seconds=%s",
            source,
            pending is not None,
            pending_freshness,
            _state_debug_summary(body_fat),
            freshness,
            _body_fat_delta_seconds(body_fat, pending, observed_at),
        )
        if pending is None:
            _LOGGER.debug(
                "Body-fat state ignored because no weight is pending: reason=no_pending_weight"
            )
            return
        correlation_delta = observed_at - pending.measured_at
        if abs(correlation_delta) > _PAIRING_WINDOW:
            _LOGGER.debug(
                "Body-fat state ignored because it is outside the pairing window: "
                "reason=outside_pairing_window"
            )
            if correlation_delta > _PAIRING_WINDOW:
                self._clear_pending_weight()
            return
        if not _is_numeric_state(body_fat):
            _LOGGER.debug(
                "Body-fat state ignored: reason=missing_or_unavailable value_kind=%s",
                _state_value_kind(body_fat),
            )
            return
        unit = str(body_fat.attributes.get(ATTR_UNIT_OF_MEASUREMENT, "%"))
        if unit not in ("", "%"):
            _LOGGER.warning(
                "Rejected a body-fat state: reason=unsupported_unit unit_kind=%s",
                _unit_kind(body_fat),
            )
            self._clear_pending_weight()
            return
        _LOGGER.debug(
            "Body-fat state completed the pending source correlation: "
            "source=%s correlation=accepted",
            source,
        )
        self._clear_pending_weight()
        try:
            measurement = create_measurement(
                source_id=self._entry.entry_id,
                measured_at=pending.measured_at,
                received_at=pending.received_at,
                weight=pending.value,
                weight_unit=pending.unit,
                body_fat_pct=body_fat.state,
                fingerprint_key=self._fingerprint_key,
                utc_offset_seconds=_utc_offset_seconds(
                    pending.measured_at, self._hass.config.time_zone
                ),
            )
        except MeasurementValidationError as error:
            _LOGGER.warning(
                "Rejected an invalid scale measurement: category=%s",
                _validation_category(error),
            )
            return
        _LOGGER.debug(
            "Canonical measurement created: %s",
            _measurement_debug_summary(measurement),
        )
        try:
            accepted = await self._hass.async_add_executor_job(self._queue.enqueue, measurement)
        except Exception as error:
            _LOGGER.debug(
                "Measurement queue enqueue failed: error_type=%s",
                type(error).__name__,
            )
            raise
        if not accepted:
            _LOGGER.debug(
                "Measurement queue decision: accepted=false reason=deduplicated points=2"
            )
            return
        _LOGGER.debug(
            "Measurement was accepted by the persistent queue as two delivery points: "
            "accepted=true points=2"
        )
        if self._delivery_trigger is not None:
            _LOGGER.debug("Triggering immediate delivery: reason=queue_acceptance")
            try:
                await self._delivery_trigger()
            except Exception as error:
                _LOGGER.debug(
                    "Immediate delivery trigger failed: error_type=%s",
                    type(error).__name__,
                )
                raise


@dataclass(slots=True)
class RuntimeData:
    bridge: MeasurementBridge
    delivery_worker: AsyncDeliveryWorker | None
    unsubscribers: tuple[Callable[[], None], ...]
    ble_receiver: BleScaleReceiver | None = None
    ble_platforms_loaded: bool = False


async def _async_reload_entry(
    hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry
) -> None:
    """Reload config entry when optional BLE settings change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_create_ble_receiver(
    hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry
) -> BleScaleReceiver | None:
    """Start the optional passive Mi Scale 2 BLE receiver if enabled in entry options."""
    if not entry.options.get(CONF_BLE_ENABLED, False):
        return None
    raw_address = str(entry.options.get(CONF_BLE_SCALE_ADDRESS, "")).strip()
    if not raw_address:
        _LOGGER.warning("Optional BLE scale receiver enabled without a configured MAC address")
        return None
    try:
        address = normalize_ble_address(raw_address)
    except ValueError:
        _LOGGER.warning("Optional BLE scale receiver disabled: invalid Bluetooth MAC address")
        return None
    receiver = BleScaleReceiver(hass, entry.entry_id, address)
    if not await receiver.async_start():
        return None
    return receiver


async def async_setup_entry(hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry) -> bool:
    """Set up local capture and the optional OAuth-backed delivery worker."""
    _LOGGER.debug("Setting up Mi Scale Google Health entry")
    storage_dir = Path(hass.config.path(".storage"))
    queue_path = storage_dir / f"{STORAGE_PREFIX}{entry.entry_id}.sqlite3"
    key_path = storage_dir / f"{STORAGE_PREFIX}{entry.entry_id}.key"
    try:
        fingerprint_key = await hass.async_add_executor_job(_load_or_create_key, key_path)
        _LOGGER.debug("Local fingerprint key initialized: ready=true")
        queue = await hass.async_add_executor_job(PersistentQueue, queue_path)
        resumed = await hass.async_add_executor_job(queue.resume_reauth_pending, datetime.now(UTC))
        _LOGGER.debug("Persistent queue initialized: reauth_points_resumed=%d", resumed)
    except Exception as error:
        _LOGGER.debug(
            "Local storage initialization failed: error_type=%s",
            type(error).__name__,
        )
        raise
    try:
        delivery_worker = await _async_create_delivery_worker(hass, entry, queue)
    except Exception as error:
        _LOGGER.debug(
            "Delivery worker initialization failed: error_type=%s",
            type(error).__name__,
        )
        raise
    delivery_lock = Lock()

    async def _async_run_delivery(trigger: str) -> None:
        if delivery_worker is None:
            _LOGGER.debug(
                "Delivery cycle skipped: reason=oauth_delivery_unavailable trigger=%s",
                trigger,
            )
            return
        async with delivery_lock:
            _LOGGER.debug("Delivery cycle started: trigger=%s", trigger)
            result = await delivery_worker.async_process_due(datetime.now(UTC))
            _LOGGER.debug(
                "Delivery cycle completed: sent=%d retried=%d terminal=%d reauth_required=%d "
                "trigger=%s",
                result.sent,
                result.retried,
                result.terminal,
                result.reauth_required,
                trigger,
            )
            if result.reauth_required:
                _LOGGER.debug("Requesting Home Assistant OAuth reauthentication")
                entry.async_start_reauth_if_available(hass)

    async def _async_run_delivery_after_acceptance() -> None:
        await _async_run_delivery("queue_acceptance")

    bridge = MeasurementBridge(
        hass,
        entry,
        queue,
        fingerprint_key,
        _async_run_delivery_after_acceptance,
    )
    bridge.log_source_snapshot(reason="setup")

    @callback
    def _weight_listener(event: Event) -> None:
        hass.async_create_task(bridge.async_handle_weight_event(event))

    @callback
    def _body_fat_listener(event: Event) -> None:
        hass.async_create_task(bridge.async_handle_body_fat_event(event))

    unsubscribers: list[Callable[[], None]] = [
        async_track_state_change_event(hass, bridge.weight_entity_id, _weight_listener),
        async_track_state_change_event(hass, bridge.body_fat_entity_id, _body_fat_listener),
        async_track_state_report_event(hass, bridge.weight_entity_id, _weight_listener),
        async_track_state_report_event(hass, bridge.body_fat_entity_id, _body_fat_listener),
        bridge.async_shutdown,
    ]
    _LOGGER.debug(
        "Registered weight and body-fat state_changed+state_reported listeners: "
        "weight_entity_id=%s body_fat_entity_id=%s delivery_worker_available=%s",
        bridge.weight_entity_id,
        bridge.body_fat_entity_id,
        delivery_worker is not None,
    )
    if delivery_worker is not None:

        @callback
        def _delivery_timer(_now: datetime) -> None:
            _LOGGER.debug("Periodic delivery timer fired")
            bridge.log_source_snapshot(reason="periodic_delivery")
            hass.async_create_task(_async_run_delivery("timer"))

        unsubscribers.append(async_track_time_interval(hass, _delivery_timer, timedelta(minutes=1)))
        hass.async_create_task(_async_run_delivery("startup"))

    ble_receiver = await _async_create_ble_receiver(hass, entry)
    if ble_receiver is not None:
        unsubscribers.append(ble_receiver.async_stop)

    update_listener = getattr(entry, "add_update_listener", None)
    if callable(update_listener):
        unsubscribers.append(update_listener(_async_reload_entry))

    runtime = RuntimeData(
        bridge=bridge,
        delivery_worker=delivery_worker,
        unsubscribers=tuple(unsubscribers),
        ble_receiver=ble_receiver,
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime
    if ble_receiver is not None:
        await hass.config_entries.async_forward_entry_setups(entry, _BLE_PLATFORMS)
        runtime.ble_platforms_loaded = True
    _LOGGER.debug(
        "Mi Scale Google Health entry setup completed: ble_receiver_enabled=%s",
        ble_receiver is not None,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MiScaleGoogleHealthConfigEntry) -> bool:
    """Unload listeners without deleting queued data or local secrets."""
    runtime: RuntimeData | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    _LOGGER.debug(
        "Unloading integration entry: runtime_present=%s unsubscribers=%s ble_platforms=%s",
        runtime is not None,
        0 if runtime is None else len(runtime.unsubscribers),
        False if runtime is None else runtime.ble_platforms_loaded,
    )
    unload_ok = True
    if runtime is not None:
        if runtime.ble_platforms_loaded:
            unload_ok = await hass.config_entries.async_unload_platforms(entry, _BLE_PLATFORMS)
        for unsubscribe in runtime.unsubscribers:
            unsubscribe()
    _LOGGER.debug("Mi Scale Google Health entry unloaded")
    return unload_ok


def _ignore_startup_or_restore_reason(
    hass: HomeAssistant,
    event: Event,
    old_state: State | None,
) -> str | None:
    """Reject startup and reload restorations so stale values never queue as new."""
    if hass.state is not CoreState.running:
        return "hass_not_running"
    if event.event_type == "state_changed":
        if old_state is None:
            return "initial_state_restore"
        if old_state.state == STATE_UNAVAILABLE:
            return "unavailable_recovery"
    return None


def _is_numeric_state(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)


def _state_value_kind(state: State | None) -> str:
    """Classify a state for diagnostics without exposing its value."""
    if state is None:
        return "missing"
    if state.state == STATE_UNKNOWN:
        return "unknown"
    if state.state == STATE_UNAVAILABLE:
        return "unavailable"
    try:
        parsed = Decimal(state.state)
    except (InvalidOperation, TypeError, ValueError):
        return "non_numeric"
    return "numeric" if parsed.is_finite() else "non_finite"


def _unit_kind(state: State | None) -> str:
    """Classify only known unit labels so arbitrary attributes never enter logs."""
    if state is None:
        return "missing"
    raw_unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if raw_unit is None:
        return "missing"
    normalized = str(raw_unit).lower()
    return {
        "": "empty",
        "%": "percent",
        "kg": "kg",
        "g": "g",
        "lb": "lb",
    }.get(normalized, "other")


def _state_debug_summary(state: State | None) -> str:
    """Return source metadata; raw fields are opt-in when this logger is DEBUG."""
    if state is None:
        return "present=false"
    summary = (
        "present=true "
        f"value_kind={_state_value_kind(state)} "
        f"unit_kind={_unit_kind(state)} "
        f"state_changed={state.last_changed == state.last_updated}"
    )
    if _LOGGER.isEnabledFor(logging.DEBUG):
        summary += (
            f" entity_id={getattr(state, 'entity_id', 'unknown')}"
            f" state={state.state!r}"
            f" unit={state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)!r}"
            f" last_changed={_debug_time(state.last_changed)}"
            f" last_updated={_debug_time(state.last_updated)}"
            f" last_reported={_debug_time(_state_observed_at(state))}"
        )
    return summary


def _debug_time(value: datetime | None) -> str:
    """Format a timestamp only for explicitly enabled debug logging."""
    return value.isoformat() if isinstance(value, datetime) else "unknown"


def _measurement_debug_summary(measurement: CanonicalMeasurement) -> str:
    """Return canonical values and times only for an explicitly enabled debug run."""
    if not _LOGGER.isEnabledFor(logging.DEBUG):
        return "values_redacted=true"
    return (
        f"weight_kg={measurement.weight_kg!r}"
        f" body_fat_pct={measurement.body_fat_pct!r}"
        f" measured_at={_debug_time(measurement.measured_at)}"
        f" received_at={_debug_time(measurement.received_at)}"
        f" utc_offset_seconds={measurement.utc_offset_seconds}"
    )


def _event_debug_suffix(event: Event) -> str:
    """Include the event timestamp only while debug logging is enabled."""
    if not _LOGGER.isEnabledFor(logging.DEBUG):
        return ""
    state = event.data.get("new_state")
    observed_at = _event_observed_at(event, state) if isinstance(state, State) else None
    return (
        f" event_time={_debug_time(getattr(event, 'time_fired', None))}"
        f" observed_at={_debug_time(observed_at)}"
    )


def _event_time_relation(event: Event, state: State | None) -> str:
    """Describe event/state ordering without logging either timestamp."""
    if state is None:
        return "unknown"
    try:
        observed_at = _event_observed_at(event, state)
        if event.time_fired < observed_at:
            return "before_observation"
        if event.time_fired > observed_at:
            return "after_observation"
        return "same_as_observation"
    except (AttributeError, TypeError):
        return "unknown"


def _event_observed_at(event: Event, state: State) -> datetime:
    """Return when Home Assistant observed this changed or repeated state write."""
    last_reported = event.data.get("last_reported")
    if isinstance(last_reported, datetime):
        return last_reported
    return _state_observed_at(state)


def _state_observed_at(state: State) -> datetime:
    """Return the latest write time, including an unchanged state report."""
    return getattr(state, "last_reported", state.last_updated)


def _body_fat_freshness(
    body_fat: State | None,
    pending: PendingWeight | None,
    observed_at: datetime | None = None,
) -> str:
    """Classify correlation timing without writing source or measurement times."""
    if body_fat is None:
        return "missing"
    if pending is None:
        return "no_pending_weight"
    try:
        delta = (observed_at or _state_observed_at(body_fat)) - pending.measured_at
        if delta < -_PAIRING_WINDOW:
            return "before_pending_weight"
        if delta > _PAIRING_WINDOW:
            return "outside_window"
    except (AttributeError, TypeError):
        return "unknown"
    return "within_window"


def _body_fat_delta_seconds(
    body_fat: State | None,
    pending: PendingWeight | None,
    observed_at: datetime | None = None,
) -> str | float:
    """Return the body-fat/pending-weight time delta for debug correlation analysis."""
    if body_fat is None or pending is None:
        return "not_applicable"
    try:
        return (
            (observed_at or _state_observed_at(body_fat)) - pending.measured_at
        ).total_seconds()
    except (AttributeError, TypeError):
        return "unknown"


def _pending_weight_freshness(pending: PendingWeight | None) -> str:
    """Classify pending-weight age without writing the measurement instant."""
    if pending is None:
        return "none"
    try:
        age = datetime.now(UTC) - pending.measured_at
    except (AttributeError, TypeError):
        return "unknown"
    if age < timedelta(0):
        return "future"
    if age <= _PAIRING_WINDOW:
        return "within_window"
    return "outside_window"


def _validation_category(error: MeasurementValidationError) -> str:
    """Map validation messages to stable, value-free diagnostic categories."""
    message = str(error)
    if "must not be empty" in message:
        return "missing_source"
    if "fingerprint_key" in message:
        return "fingerprint_key_invalid"
    if "must include a timezone" in message:
        return "timezone_missing"
    if "must not precede" in message:
        return "received_before_measured"
    if "utc_offset_seconds" in message:
        return "utc_offset_invalid"
    if "must be numeric" in message:
        return "non_numeric"
    if "must be finite" in message:
        return "non_finite"
    if "must be between" in message:
        return "out_of_range"
    if "weight_unit" in message:
        return "weight_unit_invalid"
    return "invalid_measurement"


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
