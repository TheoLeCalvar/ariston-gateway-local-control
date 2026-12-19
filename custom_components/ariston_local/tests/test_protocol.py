#!/usr/bin/env python3
"""Tests for the component's self-contained protocol layer (kura + menu).

No Home Assistant or paho-mqtt needed. Run:
    python3 -I custom_components/ariston_local/tests/test_protocol.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import clock  # noqa: E402
import critical  # noqa: E402
import identity  # noqa: E402
import kura  # noqa: E402
import limits  # noqa: E402
import menu  # noqa: E402
import entities  # noqa: E402
import energy  # noqa: E402
import override  # noqa: E402
import tprog  # noqa: E402


class Kura(unittest.TestCase):
    def test_roundtrip(self):
        data = kura.encode_payload({"U_3": ("INT32", 1)}, timestamp=False)
        self.assertEqual(data.hex(), "c2b802090a03555f3310033001")  # captured PUT
        out = kura.decode_payload(data)
        self.assertEqual(out["metrics"]["U_3"], {"type": "INT32", "value": 1})

    def test_negative_int(self):
        data = kura.encode_payload({"x": ("INT32", -7)}, timestamp=False)
        self.assertEqual(kura.decode_payload(data)["metrics"]["x"]["value"], -7)

    def test_position_kept(self):
        # field 2 (KuraPosition) is rare but surfaced as hex, not dropped
        out = kura.decode_payload(bytes.fromhex("1203aabbcc"))
        self.assertEqual(out["position"], "aabbcc")


class Identity(unittest.TestCase):
    """The BIRTH fields as the REM4 gateway sends them (serial replaced)."""
    BIRTH = {"uptime": "16", "display_name": "REM4_OT_ZB", "model_name": "N/A",
             "serial_number": "000000X00000", "firmware_version": "105.15.15b",
             "custom_attribute1": "ZB_FwVer", "custom_attribute2": "10.00.26"}

    def _parse(self, metrics):
        return identity.parse_birth(kura.decode_payload(kura.encode_payload(metrics)))

    def test_birth_fields(self):
        self.assertEqual(self._parse(self.BIRTH), {
            "model": "REM4_OT_ZB", "serial_number": "000000X00000",
            "sw_version": "105.15.15b (Zigbee 10.00.26)"})

    def test_empty_fields_are_left_out(self):
        self.assertEqual(self._parse({"model_name": "N/A", "serial_number": ""}), {})
        self.assertEqual(self._parse({"firmware_version": "1.2"}), {"sw_version": "1.2"})


class LimitsDecode(unittest.TestCase):
    def _entry(self, code, *fields):
        entry = kura._ld(1, code.encode()) + b"".join(fields)
        return kura._ld(1, entry)

    def _int(self, num, value):
        return kura._key(num, 0) + kura._varint(value)

    def test_range_and_allowed_values(self):
        body = (self._entry("U_6.3.0.0", self._int(2, 300), self._int(3, 750))
                + self._entry("U_3", self._int(3, 5), kura._ld(4, b"\x27"))
                + self._entry("T_4.3.0", self._int(2, -32768), self._int(3, 32767)))
        out = limits.decode_reply_body_hex(body.hex())
        self.assertEqual(out["U_6.3.0.0"], limits.Limits(300, 750))
        self.assertTrue(out["U_6.3.0.0"].bounded)
        self.assertEqual(out["U_3"], limits.Limits(0, 5, frozenset({0, 1, 2, 5})))
        self.assertFalse(out["T_4.3.0"].bounded)

    def test_season_options_match_the_devices(self):
        season = next(s for s in entities.SELECTS if s.menu == "3")
        self.assertEqual(set(season.options.values()), limits._allowed(b"\x27"))

    def test_unknown_mask_and_empty_body(self):
        self.assertIsNone(limits._allowed(b"\x01\x02"))
        self.assertEqual(limits.decode_reply_body_hex(""), {})


class Menu(unittest.TestCase):
    def test_map_loaded(self):
        self.assertIn("6.3.1.0.0", menu.PARAMS)

    def test_decode_scaling_and_enum(self):
        self.assertEqual(menu.decode("6.3.1.0.0", 185), (18.5, None))
        self.assertEqual(menu.decode("3", 1), (1, "Hiver"))
        self.assertEqual(menu.decode("8.3.0", 32767), (None, "N/A"))

    def test_to_raw(self):
        self.assertEqual(menu.to_raw(19.5, "x10"), 195)

    def test_heating_curve_scales(self):
        self.assertEqual(menu.decode("4.2.2", 140), (1.4, None))
        self.assertEqual(menu.to_raw(1.4, "div100"), 140)
        self.assertEqual(menu.decode("4.2.3", -50), (-5.0, None))

    def test_batch(self):
        batches = list(menu.batch_metrics([f"U_{i}" for i in range(20)]))
        self.assertEqual([len(b) for b in batches], [16, 4])
        self.assertEqual(batches[0]["P1"], ("STRING", "U_0"))


class EnumMappings(unittest.TestCase):
    """Labels confirmed byte-for-byte from the installer capture (docs/05)."""

    def test_season_mode(self):
        self.assertEqual(menu.decode("3", 0), (0, "Été"))
        self.assertEqual(menu.decode("3", 2), (2, "Chauffage seul"))
        self.assertEqual(menu.decode("3", 5), (5, "Arrêt"))

    def test_dhw_position(self):
        self.assertEqual(menu.decode("0.6", 0), (0, "Désactivé"))
        self.assertEqual(menu.decode("0.6", 2), (2, "Toujours active"))

    def test_zone_mode_and_comfort(self):
        self.assertEqual(menu.decode("0.2", 2), (2, "Manuel"))
        self.assertEqual(menu.decode("6.9.2", 1), (1, "Temporisé"))


class CriticalWrites(unittest.TestCase):
    """Parameters that only a technician at the boiler may change."""

    MANUAL = ("2.0.2", "2.2.0", "2.2.3", "2.2.8", "2.2.9", "2.3.1", "2.3.2",
              "2.3.3", "2.3.4", "2.4.7", "2.6.0", "2.6.1", "2.6.2", "2.6.3",
              "2.7.0", "2.7.1", "2.7.2", "2.8.0", "4.2.0", "4.2.5", "5.2.0",
              "5.2.5", "6.2.0", "6.2.5",
              # from the thermostat's manual
              "2.2.6", "2.2.7", "2.3.0", "2.4.8", "3.4.0", "3.9.0", "6.16.0",
              "7.1.0", "7.4.5", "7.9.1", "8.5.2", "8.6.1", "9.6.8", "9.7.1",
              "9.14.1", "9.15.0", "10.1.0", "11.0.1", "14.2.0", "16.2.5",
              "17.6.0", "17.7.1", "17.8.5", "17.16.1", "17.17.0", "19.0.0",
              "19.2.0")

    def refused(self, resource, metrics, body=None):
        with self.assertRaises(critical.CriticalWriteError):
            critical.check_write(resource, metrics, body)

    def test_blocked_under_every_prefix(self):
        for m in self.MANUAL:
            for prefix in ("U_", "T_", "C_U_", "C_T_", "u_"):
                self.refused("Menu/Par", {prefix + m: ("INT32", 1)})

    def test_blocked_wherever_the_code_is(self):
        self.refused("Menu/Par", {"U_3": 1, "U_2.3.1": 50})
        self.refused("Menu/Par", {"P1": ("STRING", "U_2.3.1")})
        self.refused("Menu/Par/U_2.3.1", {})
        self.refused("Menu/Par", {}, b"\x0a\x07U_2.3.1\x10\x32")
        self.refused("Menu/Par", {"U_2.03.1": 50})

    def test_other_writes_pass(self):
        # look-alikes of blocked numbers, and bodies without codes
        for code in ("U_3", "U_6.3.1.0.0", "U_6.9.0", "T_4.0.2", "U_2.3.10",
                     "U_6.2", "U_12.3.1", "U_6.16.6", "T_8.5.0", "T_2.5.7"):
            critical.check_write("Menu/Par", {code: ("INT32", 1)})
        critical.check_write("Func/Der", {}, override.build_der_body(1, True, 20, 1))

    def test_nothing_the_integration_writes_is_blocked(self):
        for spec in entities.NUMBERS + entities.SELECTS + entities.SWITCHES:
            self.assertIsNone(critical.blocked(spec.menu), spec.menu)


class Entities(unittest.TestCase):
    def test_all_codes_cover_specs(self):
        codes = entities.all_codes()
        self.assertIn("U_6.3.1.0.0", codes)
        self.assertIn("U_3", codes)
        # every spec's menu is mapped in menu_params.json
        for m in entities.all_menus():
            self.assertIn(m, menu.PARAMS, f"{m} missing from menu_params.json")

    def test_live_temperature_reads_use_T_prefix(self):
        codes = entities.all_codes()
        for code in ("T_4.3.0", "T_4.3.1", "T_8.3.1", "T_8.3.2", "T_8.4.0"):
            self.assertIn(code, codes)
        temps = [s for s in entities.SENSORS if s.device_class == "temperature"]
        self.assertTrue(all(s.prefix == "T_" for s in temps))
        self.assertEqual({s.menu for s in temps}, {"4.3.0", "4.3.1", "4.2.5", "8.3.1", "8.3.2", "8.3.3", "8.4.0"})

    def test_active_zone_filtering(self):
        # zone 1 only: zone 2/3 numbers and their codes drop out; DHW stays
        one = entities.numbers([1])
        menus = {s.menu for s in one}
        self.assertIn("6.3.1.0.0", menus)   # zone 1 comfort
        self.assertIn("6.9.0", menus)        # DHW (not zone-scoped)
        self.assertNotIn("6.3.1.1.0", menus)  # zone 2 comfort
        self.assertNotIn("6.3.1.2.0", menus)  # zone 3 comfort
        codes = entities.all_codes([1])
        self.assertNotIn("U_6.3.1.1.0", codes)
        self.assertNotIn("U_6.3.0.4", codes)  # zone 3 flow
        # zone 1's status and installer settings follow zones too
        self.assertIn("T_4.3.4", codes)
        self.assertFalse({"T_4.3.4", "T_4.2.2", "T_4.2.3", "T_4.2.5"}
                         & set(entities.all_codes([2])))
        # climate follows zones too
        self.assertEqual([c.zone for c in entities.climates([1])], [1])
        self.assertEqual(entities.climates([2]), [])
        # default keeps everything
        self.assertEqual(entities.numbers(), entities.NUMBERS)

    def test_climate_zone_codes_are_read(self):
        z1 = next(c for c in entities.CLIMATES if c.zone == 1)
        self.assertEqual((z1.temp_menu, z1.setpoint_menu, z1.mode_menu),
                         ("4.3.0", "4.3.1", "0.0"))
        codes = entities.all_codes()
        for code in (f"T_{z1.temp_menu}", f"T_{z1.setpoint_menu}",
                     f"U_{z1.mode_menu}"):
            self.assertIn(code, codes)
        # mode is an enum with the Manuel(2)/Programmé(3) values the climate maps
        self.assertEqual(menu.decode(z1.mode_menu, 3), (3, "Chauffage programmé"))


class Stat(unittest.TestCase):
    def test_decode_body(self):
        entry = bytes.fromhex("0804" "1006" "1a04" "0064c801")  # idx4 typ6 [0,100,200]
        body = bytes([0x0a, len(entry)]) + entry
        series = energy.decode_stat_body(body)
        self.assertEqual(series, {(6, 4): [0, 100, 200]})

    def test_series_is_lossless_and_payload_decodes(self):
        good = bytes.fromhex("0804" "1006" "1a04" "0064c801")
        no_typ = bytes.fromhex("0801" "1a01" "05")  # idx1, no Typ
        body = bytes([0x0a, len(good)]) + good + bytes([0x0a, len(no_typ)]) + no_typ
        series = energy.decode_stat_series(body)
        self.assertEqual(series, [{"typ": 6, "idx": 4, "values": [0, 100, 200]},
                                  {"typ": None, "idx": 1, "values": [5]}])
        self.assertEqual(energy.decode_stat_body(body), {(6, 4): [0, 100, 200]})
        payload = kura.encode_payload({"response.code": 200}, timestamp=False, body=body)
        self.assertEqual(energy.decode_stat_payload(payload), series)

    def test_kwh(self):
        self.assertEqual(energy.kwh([0, 124652, 487552]), 612.204)

    # DHW idx-1 window read from the gateway on 2026-10-28 at 12:10: 2-hour
    # blocks, newest last; the shower is the 2008 Wh in the 10-12 h block.
    DHW_1210 = [0, 0, 0, 0, 1033, 0, 0, 0, 0, 0, 0, 27,
                0, 0, 0, 36, 0, 0, 0, 0, 0, 0, 605, 2008]

    def test_fold_blocks_same_and_growing_window(self):
        w = self.DHW_1210
        self.assertEqual(energy.fold_blocks(None, w, 0), (0, 0))      # baseline
        self.assertEqual(energy.fold_blocks(w, list(w), 0), (0, 0))   # same read
        grown = w[:-1] + [2508]                     # the open block grows
        self.assertEqual(energy.fold_blocks(w, grown, 0), (500, 0))

    def test_fold_blocks_window_rolls(self):
        w = self.DHW_1210
        rolled = w[1:] + [300]                      # next block, 300 Wh in it
        self.assertEqual(energy.fold_blocks(w, rolled, 1), (300, 1))
        # gateway not rolled yet although the clock crossed the boundary
        self.assertEqual(energy.fold_blocks(w, list(w), 1), (0, 0))
        # two blocks later, and the previous newest block still grew by 92
        later = w[2:-1] + [2100, 0, 750]
        self.assertEqual(energy.fold_blocks(w, later, 2), (92 + 750, 2))

    def test_fold_blocks_rejects_reads_that_dont_line_up(self):
        w = self.DHW_1210
        self.assertEqual(energy.fold_blocks(w, [0] * 24, 0), (0, None))  # glitch
        self.assertEqual(energy.fold_blocks(w, w[:-1] + [10], 0), (0, None))  # shrank

    def test_fold_blocks_long_gap_and_dst(self):
        w = self.DHW_1210
        fresh = [5] * 24
        self.assertEqual(energy.fold_blocks(w, fresh, 30), (120, 30))  # all new
        # local clock stepped back (DST end): treated as no time passed
        self.assertEqual(energy.fold_blocks(w, list(w), -1), (0, 0))

    def test_block_number_on_even_local_hours(self):
        # (stdlib datetime is shadowed by the integration's datetime.py on this
        # test's sys.path, so a tiny stand-in with the two methods used)
        class At:
            def __init__(self, utc_h, utc_m, offset_h):
                self._ts = 1793145600 + utc_h * 3600 + utc_m * 60  # 2026-10-28 00:00Z
                self._off = offset_h * 3600

            def timestamp(self):
                return self._ts

            def utcoffset(self):
                return type("Off", (), {"total_seconds": lambda _s, o=self._off: o})()

        b = energy.block_number
        # 10:00 and 11:59 CET are the same block, 12:00 CET the next one
        self.assertEqual(b(At(9, 0, 1)), b(At(10, 59, 1)))
        self.assertEqual(b(At(11, 0, 1)), b(At(9, 0, 1)) + 1)
        # blocks follow *local* even hours: 09:30Z is 10:30 CET, block of 10:00
        self.assertEqual(b(At(9, 30, 1)), b(At(9, 0, 1)))
        # ...whereas with a UTC clock the same instant is in the 08-10 block
        self.assertEqual(b(At(9, 30, 0)), b(At(9, 30, 1)) - 1)


class Clock(unittest.TestCase):
    PARIS = ZoneInfo("Europe/Paris")

    def test_device_time_is_the_local_wall_clock(self):
        # winter: the end read back from a hold created at 13:18 CET for 3 hours
        end = datetime(2026, 11, 4, 16, 18, tzinfo=self.PARIS)
        self.assertEqual(clock.to_device(end), 1793809080)
        self.assertEqual(clock.from_device(1793809080, self.PARIS), end)
        self.assertEqual(clock.from_device(1793809080, self.PARIS).utcoffset(),
                         timedelta(hours=1))

    def test_summer_time(self):
        end = datetime(2026, 7, 1, 12, 0, tzinfo=self.PARIS)
        self.assertEqual(clock.to_device(end),
                         int(datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(clock.from_device(clock.to_device(end), self.PARIS), end)

    def test_same_instant_in_another_zone_gives_that_zones_clock(self):
        utc = datetime(2026, 11, 4, 15, 18, tzinfo=timezone.utc)
        self.assertEqual(clock.to_device(utc.astimezone(self.PARIS)), 1793809080)


class Override(unittest.TestCase):
    def test_build_matches_captured_put(self):
        # captured: zone 1, enable, 18.0 C, end epoch 1793124000
        body = override.build_der_body(1, True, 18.0, 1793124000)
        self.assertEqual(body.hex(), "0a0d0801100118b40120a0cd83d706")

    def test_roundtrip(self):
        body = override.build_der_body(1, True, 18.0, 1793124000)
        info = override.parse_der_body(body)
        self.assertEqual(info, {"zone": 1, "enabled": True, "temp": 18.0,
                                "end": 1793124000})

    def test_idle_parses_inactive(self):
        body = override.build_der_body(1, False, 0, 0)
        info = override.parse_der_body(body)
        self.assertFalse(info["enabled"])
        self.assertIsNone(info["temp"])


class Holiday(unittest.TestCase):
    # captured PUT Func/SpecF enabling holiday until 2026-10-27 23:59Z
    CAP = ("c2b802440a137265717565737465722e636c69656e742e69641005422b4b6170756"
           "1506f6f6c2d313739333132303238323839382d383039303631393536353139363"
           "53837373731c2b8020b0a0154100330c4f584d706c2b8020a0a044d6f646510033"
           "004c2b802240a0a726571756573742e6964100542142d3536353332323931323932"
           "3237333931393238")

    def test_holiday_put_metrics(self):
        m = kura.decode_payload(bytes.fromhex(self.CAP))["metrics"]
        self.assertEqual(m["Mode"], {"type": "INT32", "value": 4})
        self.assertEqual(m["T"], {"type": "INT32", "value": 1793145540})


class TProg(unittest.TestCase):
    # captured Func/TProg reply bodies (docs/05)
    ID1 = ("0a450801100f1a100a0207061204081c10011204085c10001a1f0a050102030405"
           "1204081a10011204082210001204084610011204085e100020b901289b01"
           "3000380040004800")
    ID7 = ("0a710807100f1a0f0a01071204082010011204085810001a1e0a0401020304"
           "1204081810011204082010001204084010011204085810001a1b0a0105"
           "12040818100112040820100012040 83c10011204085c10001a0f0a0106"
           "1204081c10011204085e100020b90128aa013000380040004800").replace(" ", "")

    def test_id1_decodes_to_known_schedule(self):
        p = tprog.decode_reply_body_hex(self.ID1)
        self.assertEqual(p["id"], 1)
        self.assertEqual(p["slot_minutes"], 15)
        self.assertEqual((p["comfort"], p["eco"]), (18.5, 15.5))
        # weekend profile (days 7,6) and weekday profile (1-5), owner-confirmed
        self.assertEqual(p["profiles"][0]["days"], [7, 6])
        self.assertEqual(p["profiles"][0]["windows"], [["07:00", "23:00"]])
        self.assertEqual(p["profiles"][1]["days"], [1, 2, 3, 4, 5])
        self.assertEqual(p["profiles"][1]["windows"],
                         [["06:30", "08:30"], ["17:30", "23:30"]])

    def test_id7_profiles(self):
        p = tprog.decode_reply_body_hex(self.ID7)
        self.assertEqual(p["id"], 7)
        self.assertEqual([pr["days"] for pr in p["profiles"]],
                         [[7], [1, 2, 3, 4], [5], [6]])

    def test_build_round_trips_byte_for_byte(self):
        for hexs in (self.ID1, self.ID7):
            p = tprog.decode_reply_body_hex(hexs)
            self.assertEqual(tprog.build_tprog_body(p).hex(), hexs.lower())

    def test_hhmm_slot_conversion(self):
        self.assertEqual(tprog.hhmm_to_slot("06:30", 15), 26)
        self.assertEqual(tprog.hhmm_to_slot("23:30", 15), 94)
        self.assertEqual(tprog.windows_to_transitions([["06:30", "08:30"]], 15),
                         [[26, 1], [34, 0]])

    def test_apply_setpoints_keeps_schedule(self):
        p = tprog.decode_reply_body_hex(self.ID1)
        out = tprog.apply_changes(p, comfort=20.0)
        self.assertEqual(out["comfort"], 20.0)
        self.assertEqual(out["profiles"], p["profiles"])  # untouched

    def test_apply_profiles_rebuilds_known_body(self):
        # feeding id1's own windows back in reproduces its body byte-for-byte
        p = tprog.decode_reply_body_hex(self.ID1)
        profiles = [{"days": pr["days"], "windows": pr["windows"]}
                    for pr in p["profiles"]]
        out = tprog.apply_changes(p, profiles=profiles)
        self.assertEqual(tprog.build_tprog_body(out).hex(), self.ID1.lower())

    def test_empty_body_is_none(self):
        self.assertIsNone(tprog.decode_reply_body_hex(""))

    def test_day_range_label(self):
        self.assertEqual(tprog.day_range_label([1, 2, 3, 4, 5]), "Mon–Fri")
        self.assertEqual(tprog.day_range_label([7, 6]), "Sat–Sun")
        self.assertEqual(tprog.day_range_label([5]), "Fri")
        self.assertEqual(tprog.day_range_label([1, 3]), "Mon, Wed")

    def test_describe_profiles_is_legible(self):
        p = tprog.decode_reply_body_hex(self.ID1)
        self.assertEqual(
            tprog.describe_profiles(p["profiles"], step=p["slot_minutes"]),
            ["Sat–Sun: 07:00–23:00",
             "Mon–Fri: 06:30–08:30, 17:30–23:30"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
