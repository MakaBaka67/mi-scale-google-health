"""Synthetic unit tests for the pure-Python Mi Scale 2 (0x181B) BLE module."""

from __future__ import annotations

import struct
import unittest

from custom_components.mi_scale_google_health.core.ble_scale import (
    ScaleV2SessionTracker,
    normalize_ble_address,
    parse_rtc_timestamp,
    parse_scale_v2_payload,
)


def _build_scale2_payload(
    *,
    mass_kg: float,
    impedance_ohm: int = 0,
    rtc: tuple[int, int, int, int, int, int] = (2026, 6, 15, 8, 30, 0),
    mass_stabilized: bool = False,
    mass_removed: bool = False,
    impedance_stabilized: bool = False,
    unit: str = "kg",
) -> bytes:
    """Build a synthetic 13-byte 0x181B payload."""
    byte0 = 0x02
    byte1 = 0x04  # standard fixed bit observed on Mi Scale 2 frames
    if unit == "lb":
        byte0 = 0x03
        raw_mass = round(mass_kg / 0.0045359237)
    elif unit == "catty":
        byte0 = 0x02
        byte1 |= 1 << 6
        raw_mass = round(mass_kg / 0.005)
    else:
        raw_mass = round(mass_kg * 200)

    if mass_removed:
        byte1 |= 1 << 7
    if mass_stabilized:
        byte1 |= 1 << 5
    if impedance_stabilized:
        byte1 |= 1 << 1

    year, month, day, hour, minute, second = rtc
    return struct.pack(
        "<BBHBBBBBHH",
        byte0,
        byte1,
        year,
        month,
        day,
        hour,
        minute,
        second,
        impedance_ohm,
        raw_mass,
    )


class BleScaleParserTests(unittest.TestCase):
    def test_parses_synthetic_kg_lb_and_catty_payloads(self) -> None:
        kg_frame = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert kg_frame is not None
        self.assertEqual(kg_frame.mass_kg, 76.4)
        self.assertEqual(kg_frame.impedance_ohm, 512)
        self.assertEqual(kg_frame.rtc_timestamp, (2026, 6, 15, 8, 30, 17))
        self.assertTrue(kg_frame.mass_stabilized)
        self.assertTrue(kg_frame.mass_removed)
        self.assertTrue(kg_frame.impedance_stabilized)
        self.assertEqual(kg_frame.unit, "kg")

        lb_frame = parse_scale_v2_payload(
            _build_scale2_payload(mass_kg=75.0, unit="lb", mass_stabilized=True)
        )
        assert lb_frame is not None
        self.assertEqual(lb_frame.unit, "lb")
        self.assertAlmostEqual(lb_frame.mass_kg, 75.0, places=2)

        catty_frame = parse_scale_v2_payload(
            _build_scale2_payload(mass_kg=70.5, unit="catty", mass_stabilized=True)
        )
        assert catty_frame is not None
        self.assertEqual(catty_frame.unit, "catty")
        self.assertAlmostEqual(catty_frame.mass_kg, 70.5, places=2)

    def test_rejects_wrong_payload_lengths(self) -> None:
        self.assertIsNone(parse_scale_v2_payload(b""))
        self.assertIsNone(parse_scale_v2_payload(b"\x02\xa6" + b"\x00" * 10))
        self.assertIsNone(parse_scale_v2_payload(b"\x02\xa6" + b"\x00" * 12))

    def test_normalizes_ble_addresses_and_rejects_invalid_values(self) -> None:
        self.assertEqual(normalize_ble_address("aa:bb:cc:dd:ee:ff"), "AA:BB:CC:DD:EE:FF")
        self.assertEqual(normalize_ble_address(" aa-bb-cc-dd-ee-ff "), "AA:BB:CC:DD:EE:FF")
        self.assertEqual(normalize_ble_address("aabbccddeeff"), "AA:BB:CC:DD:EE:FF")
        with self.assertRaises(ValueError):
            normalize_ble_address("not-a-mac")
        with self.assertRaises(ValueError):
            normalize_ble_address("AA:BB:CC:DD:EE")

    def test_validates_persisted_rtc_timestamps(self) -> None:
        self.assertEqual(
            parse_rtc_timestamp([2026, 6, 15, 8, 30, 17]),
            (2026, 6, 15, 8, 30, 17),
        )
        self.assertIsNone(parse_rtc_timestamp(None))
        self.assertIsNone(parse_rtc_timestamp([2026, 6, 15]))
        self.assertIsNone(parse_rtc_timestamp([True, 6, 15, 8, 30, 17]))
        self.assertIsNone(parse_rtc_timestamp([70000, 6, 15, 8, 30, 17]))


class BleScaleSessionTrackerTests(unittest.TestCase):
    def test_suppresses_cold_start_removed_payload_and_persists_baseline(self) -> None:
        tracker = ScaleV2SessionTracker()
        stale = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert stale is not None

        first = tracker.process_frame(stale)
        self.assertEqual(first.decision, "suppressed_cold_start")
        self.assertIsNone(first.mass_kg)
        self.assertIsNone(first.impedance_ohm)
        self.assertFalse(first.stabilized)
        self.assertEqual(first.non_stabilized_mass_kg, 76.4)
        self.assertEqual(first.persist_rtc_timestamp, (2026, 6, 15, 8, 30, 17))

        repeat = tracker.process_frame(stale)
        self.assertEqual(repeat.decision, "suppressed_duplicate")
        self.assertIsNone(repeat.mass_kg)
        self.assertFalse(repeat.stabilized)
        self.assertIsNone(repeat.persist_rtc_timestamp)

    def test_recovers_removed_payload_after_measuring_and_resets_on_repeat(self) -> None:
        tracker = ScaleV2SessionTracker()
        measuring = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=75.9,
                rtc=(2026, 6, 15, 8, 30, 12),
                mass_stabilized=False,
                mass_removed=False,
            )
        )
        removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert measuring is not None and removed is not None

        step1 = tracker.process_frame(measuring)
        self.assertEqual(step1.decision, "measuring")
        self.assertIsNone(step1.mass_kg)
        self.assertFalse(step1.stabilized)

        step2 = tracker.process_frame(removed)
        self.assertEqual(step2.decision, "recovered_session")
        self.assertEqual(step2.mass_kg, 76.4)
        self.assertEqual(step2.impedance_ohm, 512)
        self.assertTrue(step2.stabilized)
        self.assertTrue(step2.should_auto_reset_stabilized)
        self.assertEqual(step2.persist_rtc_timestamp, (2026, 6, 15, 8, 30, 17))

        step3 = tracker.process_frame(removed)
        self.assertEqual(step3.decision, "suppressed_duplicate")
        self.assertIsNone(step3.mass_kg)
        self.assertIsNone(step3.impedance_ohm)
        self.assertFalse(step3.stabilized)

    def test_recovers_impedance_when_weight_only_stabilized_preceded_step_off(self) -> None:
        tracker = ScaleV2SessionTracker()
        weight_only = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=0,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=False,
                impedance_stabilized=False,
            )
        )
        removed_with_imp = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert weight_only is not None and removed_with_imp is not None

        step1 = tracker.process_frame(weight_only)
        self.assertEqual(step1.decision, "published_live")
        self.assertEqual(step1.mass_kg, 76.4)
        self.assertIsNone(step1.impedance_ohm)
        self.assertTrue(step1.stabilized)

        step2 = tracker.process_frame(removed_with_imp)
        self.assertEqual(step2.decision, "recovered_session")
        self.assertEqual(step2.mass_kg, 76.4)
        self.assertEqual(step2.impedance_ohm, 512)
        self.assertTrue(step2.stabilized)

    def test_persisted_rtc_blocks_stale_replay_and_recovers_newer_weigh_in(self) -> None:
        persisted_rtc = (2026, 6, 15, 8, 30, 17)
        tracker = ScaleV2SessionTracker(initial_last_rtc=persisted_rtc)

        stale_replay = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=persisted_rtc,
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        newer_removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.1,
                impedance_ohm=508,
                rtc=(2026, 6, 16, 8, 15, 42),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert stale_replay is not None and newer_removed is not None

        replayed = tracker.process_frame(stale_replay)
        self.assertEqual(replayed.decision, "suppressed_duplicate")
        self.assertIsNone(replayed.mass_kg)
        self.assertFalse(replayed.stabilized)

        recovered = tracker.process_frame(newer_removed)
        self.assertEqual(recovered.decision, "recovered_newer_rtc")
        self.assertEqual(recovered.mass_kg, 76.1)
        self.assertEqual(recovered.impedance_ohm, 508)
        self.assertTrue(recovered.stabilized)
        self.assertTrue(recovered.should_auto_reset_stabilized)
        self.assertEqual(recovered.persist_rtc_timestamp, (2026, 6, 16, 8, 15, 42))

    def test_rejects_older_cached_removed_after_aborted_step_on(self) -> None:
        tracker = ScaleV2SessionTracker()
        aborted = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=75.0,
                rtc=(2026, 6, 15, 8, 30, 25),
                mass_stabilized=False,
                mass_removed=False,
            )
        )
        older_cached = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert aborted is not None and older_cached is not None

        tracker.process_frame(aborted)
        reverted = tracker.process_frame(older_cached)
        self.assertEqual(reverted.decision, "suppressed_cold_start")
        self.assertIsNone(reverted.mass_kg)
        self.assertIsNone(reverted.impedance_ohm)
        self.assertFalse(reverted.stabilized)

    def test_recovers_after_battery_swap_resets_rtc(self) -> None:
        tracker = ScaleV2SessionTracker(initial_last_rtc=(2026, 6, 15, 8, 30, 17))
        measuring = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=75.8,
                rtc=(1970, 1, 1, 0, 0, 10),
                mass_stabilized=False,
                mass_removed=False,
            )
        )
        removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.0,
                impedance_ohm=505,
                rtc=(1970, 1, 1, 0, 0, 15),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert measuring is not None and removed is not None

        tracker.process_frame(measuring)
        recovered = tracker.process_frame(removed)
        self.assertEqual(recovered.decision, "recovered_session")
        self.assertEqual(recovered.mass_kg, 76.0)
        self.assertEqual(recovered.impedance_ohm, 505)
        self.assertEqual(recovered.persist_rtc_timestamp, (1970, 1, 1, 0, 0, 15))

    def test_ignores_sentinel_impedance_empty_and_unsettled_removed_frames(self) -> None:
        tracker = ScaleV2SessionTracker()
        sentinel_imp = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=0xFFFE,
                rtc=(2026, 6, 15, 8, 30, 17),
                mass_stabilized=True,
                mass_removed=False,
                impedance_stabilized=True,
            )
        )
        empty = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=0.0,
                rtc=(2026, 6, 15, 8, 30, 18),
                mass_stabilized=False,
                mass_removed=True,
            )
        )
        unsettled_removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=0.2,
                rtc=(2026, 6, 15, 8, 30, 19),
                mass_stabilized=False,
                mass_removed=True,
            )
        )
        assert sentinel_imp is not None and empty is not None and unsettled_removed is not None

        res_live = tracker.process_frame(sentinel_imp)
        self.assertEqual(res_live.mass_kg, 76.4)
        self.assertIsNone(res_live.impedance_ohm)

        res_empty = tracker.process_frame(empty)
        self.assertEqual(res_empty.decision, "empty_reset")
        self.assertFalse(res_empty.stabilized)

        res_unsettled = tracker.process_frame(unsettled_removed)
        self.assertEqual(res_unsettled.decision, "ignored_removed_unsettled")
        self.assertFalse(res_unsettled.stabilized)

    def test_suppresses_step_off_echo_when_rtc_ticks_after_live_publish(self) -> None:
        tracker = ScaleV2SessionTracker()
        live = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 5, 12),
                mass_stabilized=True,
                mass_removed=False,
                impedance_stabilized=True,
            )
        )
        step_off_ticked = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 5, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert live is not None and step_off_ticked is not None

        res_live = tracker.process_frame(live)
        self.assertEqual(res_live.decision, "published_live")
        self.assertTrue(res_live.stabilized)

        res_echo = tracker.process_frame(step_off_ticked)
        self.assertEqual(res_echo.decision, "suppressed_step_off_echo")
        self.assertIsNone(res_echo.mass_kg)
        self.assertIsNone(res_echo.impedance_ohm)
        self.assertFalse(res_echo.stabilized)
        self.assertFalse(res_echo.should_auto_reset_stabilized)
        self.assertEqual(res_echo.persist_rtc_timestamp, (2026, 6, 15, 8, 5, 17))

        # Repeated step-off packet stays suppressed.
        res_repeat = tracker.process_frame(step_off_ticked)
        self.assertEqual(res_repeat.decision, "suppressed_duplicate")
        self.assertFalse(res_repeat.stabilized)

    def test_step_off_echo_does_not_block_impedance_or_later_weigh_in(self) -> None:
        # 1) Socks weight-only live followed by socks step-off (+5s) is suppressed.
        socks_tracker = ScaleV2SessionTracker()
        socks_live = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=0,
                rtc=(2026, 6, 15, 8, 5, 12),
                mass_stabilized=True,
                mass_removed=False,
                impedance_stabilized=False,
            )
        )
        socks_removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=0,
                rtc=(2026, 6, 15, 8, 5, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=False,
            )
        )
        assert socks_live is not None and socks_removed is not None
        socks_tracker.process_frame(socks_live)
        res_socks = socks_tracker.process_frame(socks_removed)
        self.assertEqual(res_socks.decision, "suppressed_step_off_echo")
        self.assertFalse(res_socks.stabilized)

        # 2) Weight-only live followed by barefoot step-off (+5s, WITH impedance) still recovers.
        barefoot_tracker = ScaleV2SessionTracker()
        barefoot_removed = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 5, 17),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert barefoot_removed is not None
        barefoot_tracker.process_frame(socks_live)
        res_barefoot = barefoot_tracker.process_frame(barefoot_removed)
        self.assertEqual(res_barefoot.decision, "recovered_session")
        self.assertEqual(res_barefoot.impedance_ohm, 512)
        self.assertTrue(res_barefoot.stabilized)

        # 3) Identical weight+impedance the next day (> 60s later) still recovers.
        next_day_tracker = ScaleV2SessionTracker()
        live_day1 = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 15, 8, 5, 12),
                mass_stabilized=True,
                mass_removed=False,
                impedance_stabilized=True,
            )
        )
        removed_day2 = parse_scale_v2_payload(
            _build_scale2_payload(
                mass_kg=76.4,
                impedance_ohm=512,
                rtc=(2026, 6, 16, 8, 5, 12),
                mass_stabilized=True,
                mass_removed=True,
                impedance_stabilized=True,
            )
        )
        assert live_day1 is not None and removed_day2 is not None
        next_day_tracker.process_frame(live_day1)
        res_day2 = next_day_tracker.process_frame(removed_day2)
        self.assertEqual(res_day2.decision, "recovered_newer_rtc")
        self.assertEqual(res_day2.mass_kg, 76.4)
        self.assertEqual(res_day2.impedance_ohm, 512)
        self.assertTrue(res_day2.stabilized)
