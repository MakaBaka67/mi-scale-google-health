"""Pure-Python parser and session tracker for Mi Body Composition Scale 2 (0x181B)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final

SERVICE_SCALE2_UUID: Final = "0000181b-0000-1000-8000-00805f9b34fb"
_SCALE2_PAYLOAD_LENGTH: Final = 13
_MAX_VALID_IMPEDANCE_OHM: Final = 3000
_STEP_OFF_ECHO_MAX_SECONDS: Final = 60
_HEX_MAC_RE: Final = re.compile(r"^[0-9A-F]{12}$")

type ScaleRtcTimestamp = tuple[int, int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class ScaleV2Frame:
    """Decoded 13-byte 0x181B service data payload."""

    rtc_timestamp: ScaleRtcTimestamp
    mass_kg: float
    impedance_ohm: int
    mass_stabilized: bool
    mass_removed: bool
    impedance_stabilized: bool
    unit: str


@dataclass(frozen=True, slots=True)
class ScaleV2Update:
    """Decision and sensor values derived from a single 0x181B frame."""

    non_stabilized_mass_kg: float
    mass_kg: float | None
    impedance_ohm: int | None
    stabilized: bool
    should_auto_reset_stabilized: bool
    decision: str
    frame_kind: str
    has_valid_impedance: bool
    persist_rtc_timestamp: ScaleRtcTimestamp | None = None


def normalize_ble_address(address: str) -> str:
    """Normalize a Bluetooth MAC address to canonical AA:BB:CC:DD:EE:FF format."""
    cleaned = address.strip().upper().replace(":", "").replace("-", "")
    if not _HEX_MAC_RE.fullmatch(cleaned):
        raise ValueError("invalid Bluetooth MAC address")
    return ":".join(cleaned[index : index + 2] for index in range(0, 12, 2))


def parse_rtc_timestamp(raw: object) -> ScaleRtcTimestamp | None:
    """Validate a persisted 6-element RTC timestamp tuple/list."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 6:
        return None
    values: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            return None
        values.append(item)
    year, month, day, hour, minute, second = values
    if not (0 <= year <= 65535):
        return None
    if not (0 <= month <= 255 and 0 <= day <= 255):
        return None
    if not (0 <= hour <= 255 and 0 <= minute <= 255 and 0 <= second <= 255):
        return None
    return (year, month, day, hour, minute, second)


def parse_scale_v2_payload(data: bytes) -> ScaleV2Frame | None:
    """Parse a 13-byte Xiaomi Mi Body Composition Scale 2 (0x181B) payload."""
    if len(data) != _SCALE2_PAYLOAD_LENGTH:
        return None

    control_byte_0 = data[0]
    control_byte_1 = data[1]

    mass_in_pounds = bool(control_byte_0 & (1 << 0))
    mass_removed = bool(control_byte_1 & (1 << 7))
    mass_in_catty = bool(control_byte_1 & (1 << 6))
    mass_stabilized = bool(control_byte_1 & (1 << 5))
    impedance_stabilized = bool(control_byte_1 & (1 << 1))
    mass_in_kilograms = not mass_in_catty and not mass_in_pounds

    rtc_timestamp: ScaleRtcTimestamp = (
        int.from_bytes(data[2:4], byteorder="little"),
        data[4],
        data[5],
        data[6],
        data[7],
        data[8],
    )
    impedance_ohm = int.from_bytes(data[9:11], byteorder="little")
    mass_raw = float(int.from_bytes(data[11:13], byteorder="little"))

    if mass_in_kilograms:
        mass_kg = mass_raw / 200.0
        unit = "kg"
    elif mass_in_pounds:
        mass_kg = mass_raw * 0.0045359237
        unit = "lb"
    else:
        mass_kg = mass_raw * 0.005
        unit = "catty"

    return ScaleV2Frame(
        rtc_timestamp=rtc_timestamp,
        mass_kg=mass_kg,
        impedance_ohm=impedance_ohm,
        mass_stabilized=mass_stabilized,
        mass_removed=mass_removed,
        impedance_stabilized=impedance_stabilized,
        unit=unit,
    )


def _has_valid_impedance(frame: ScaleV2Frame) -> bool:
    return (
        frame.impedance_stabilized
        and 0 < frame.impedance_ohm < _MAX_VALID_IMPEDANCE_OHM
    )


def _classify_frame(frame: ScaleV2Frame) -> str:
    if frame.mass_kg <= 0:
        return "empty"
    if not frame.mass_removed:
        if not frame.mass_stabilized:
            return "measuring"
        return (
            "stabilized_live_with_impedance"
            if _has_valid_impedance(frame)
            else "stabilized_live"
        )
    if not frame.mass_stabilized:
        return "removed_unsettled"
    return (
        "stabilized_removed_with_impedance"
        if _has_valid_impedance(frame)
        else "stabilized_removed"
    )


def _rtc_within_seconds(
    earlier: ScaleRtcTimestamp,
    later: ScaleRtcTimestamp,
    *,
    max_seconds: int = _STEP_OFF_ECHO_MAX_SECONDS,
) -> bool:
    """Return True if later is within [0, max_seconds] after earlier."""
    if earlier == later:
        return True
    try:
        delta = (datetime(*later) - datetime(*earlier)).total_seconds()
    except ValueError:
        return False
    return 0 <= delta <= max_seconds


class ScaleV2SessionTracker:
    """Track Mi Scale 2 weighing sessions to recover missed pre-step-off packets safely.

    The scale broadcasts finalized measurements with mass_removed=False only
    briefly before the user steps off, then keeps re-advertising the finalized
    measurement (with its 7-byte RTC timestamp) with mass_removed=True.

    A mass_removed=True finalized frame is recovered once when mass or impedance
    has not yet been published for that weighing and either:
    - an active on-scale session was observed at or before that timestamp, or
    - a baseline RTC timestamp was already observed (in memory or restored from
      storage) and the frame carries a strictly newer timestamp.

    If a live stabilized reading was just published and the user steps off within
    60 seconds with the exact same mass and impedance (even if the scale's RTC
    ticked forward by a few seconds before step-off), that step-off echo is
    suppressed immediately so stabilized resets to False without duplicating.
    """

    def __init__(self, *, initial_last_rtc: ScaleRtcTimestamp | None = None) -> None:
        self._session_rtc: ScaleRtcTimestamp | None = None
        self._last_rtc: ScaleRtcTimestamp | None = initial_last_rtc
        self._published_mass_rtc: ScaleRtcTimestamp | None = initial_last_rtc
        self._published_impedance_rtc: ScaleRtcTimestamp | None = initial_last_rtc
        self._live_final_reading: tuple[float, int | None, ScaleRtcTimestamp] | None = None

    @property
    def last_rtc(self) -> ScaleRtcTimestamp | None:
        """Return the latest finalized or baseline scale RTC timestamp seen."""
        return self._last_rtc

    def process_frame(self, frame: ScaleV2Frame) -> ScaleV2Update:
        """Evaluate a decoded frame and return sensor updates plus redacted metadata."""
        frame_kind = _classify_frame(frame)
        has_impedance = _has_valid_impedance(frame)
        impedance_value = frame.impedance_ohm if has_impedance else None
        timestamp = frame.rtc_timestamp

        if frame.mass_kg <= 0:
            self._session_rtc = None
            self._live_final_reading = None
            return ScaleV2Update(
                non_stabilized_mass_kg=0.0,
                mass_kg=None,
                impedance_ohm=None,
                stabilized=False,
                should_auto_reset_stabilized=False,
                decision="empty_reset",
                frame_kind=frame_kind,
                has_valid_impedance=False,
            )

        if not frame.mass_removed:
            if not frame.mass_stabilized:
                self._session_rtc = timestamp
                self._live_final_reading = None
                return ScaleV2Update(
                    non_stabilized_mass_kg=frame.mass_kg,
                    mass_kg=None,
                    impedance_ohm=None,
                    stabilized=False,
                    should_auto_reset_stabilized=False,
                    decision="measuring",
                    frame_kind=frame_kind,
                    has_valid_impedance=False,
                )

            persist_rtc = timestamp if self._last_rtc != timestamp else None
            self._last_rtc = timestamp
            self._published_mass_rtc = timestamp
            self._live_final_reading = (frame.mass_kg, impedance_value, timestamp)
            if has_impedance:
                self._published_impedance_rtc = timestamp
                self._session_rtc = None
            else:
                # Weight stabilized before impedance: keep the session open so a
                # post-step-off 0xA6 packet can still deliver impedance.
                self._session_rtc = timestamp

            return ScaleV2Update(
                non_stabilized_mass_kg=frame.mass_kg,
                mass_kg=frame.mass_kg,
                impedance_ohm=impedance_value,
                stabilized=True,
                should_auto_reset_stabilized=False,
                decision="published_live",
                frame_kind=frame_kind,
                has_valid_impedance=has_impedance,
                persist_rtc_timestamp=persist_rtc,
            )

        if not frame.mass_stabilized:
            return ScaleV2Update(
                non_stabilized_mass_kg=frame.mass_kg,
                mass_kg=None,
                impedance_ohm=None,
                stabilized=False,
                should_auto_reset_stabilized=False,
                decision="ignored_removed_unsettled",
                frame_kind=frame_kind,
                has_valid_impedance=False,
            )

        if self._is_live_step_off_echo(frame.mass_kg, impedance_value, timestamp):
            persist_rtc = timestamp if self._last_rtc != timestamp else None
            self._last_rtc = timestamp
            self._published_mass_rtc = timestamp
            if has_impedance:
                self._published_impedance_rtc = timestamp
            self._session_rtc = None
            self._live_final_reading = None
            return ScaleV2Update(
                non_stabilized_mass_kg=frame.mass_kg,
                mass_kg=None,
                impedance_ohm=None,
                stabilized=False,
                should_auto_reset_stabilized=False,
                decision="suppressed_step_off_echo",
                frame_kind=frame_kind,
                has_valid_impedance=has_impedance,
                persist_rtc_timestamp=persist_rtc,
            )

        mass_missing = self._published_mass_rtc != timestamp
        impedance_missing = has_impedance and self._published_impedance_rtc != timestamp
        in_active_session = self._session_rtc is not None and timestamp >= self._session_rtc
        strictly_newer = self._last_rtc is not None and timestamp > self._last_rtc

        if (mass_missing or impedance_missing) and (in_active_session or strictly_newer):
            decision = "recovered_session" if in_active_session else "recovered_newer_rtc"
            persist_rtc = timestamp if self._last_rtc != timestamp else None
            self._last_rtc = timestamp
            self._published_mass_rtc = timestamp
            if has_impedance:
                self._published_impedance_rtc = timestamp
            self._session_rtc = None
            self._live_final_reading = None
            return ScaleV2Update(
                non_stabilized_mass_kg=frame.mass_kg,
                mass_kg=frame.mass_kg,
                impedance_ohm=impedance_value,
                stabilized=True,
                should_auto_reset_stabilized=True,
                decision=decision,
                frame_kind=frame_kind,
                has_valid_impedance=has_impedance,
                persist_rtc_timestamp=persist_rtc,
            )

        persist_rtc = None
        if self._last_rtc is None:
            self._last_rtc = timestamp
            persist_rtc = timestamp
            decision = "suppressed_cold_start"
        elif (not mass_missing and not impedance_missing) or timestamp == self._last_rtc:
            decision = "suppressed_duplicate"
        else:
            decision = "suppressed_stale_rtc"

        if self._session_rtc is not None and timestamp >= self._session_rtc:
            self._session_rtc = None

        return ScaleV2Update(
            non_stabilized_mass_kg=frame.mass_kg,
            mass_kg=None,
            impedance_ohm=None,
            stabilized=False,
            should_auto_reset_stabilized=False,
            decision=decision,
            frame_kind=frame_kind,
            has_valid_impedance=has_impedance,
            persist_rtc_timestamp=persist_rtc,
        )

    def _is_live_step_off_echo(
        self,
        mass_kg: float,
        impedance_ohm: int | None,
        timestamp: ScaleRtcTimestamp,
    ) -> bool:
        """Return True if a removed frame echoes the just-published live reading."""
        if self._live_final_reading is None:
            return False
        live_mass, live_impedance, live_rtc = self._live_final_reading
        return (
            live_mass == mass_kg
            and live_impedance == impedance_ohm
            and _rtc_within_seconds(live_rtc, timestamp)
        )
