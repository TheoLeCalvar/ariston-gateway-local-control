"""HA-level tests: set the integration up against a fake gateway (no MQTT).

The protocol layer has its own stdlib tests (custom_components/ariston_local/
tests/test_protocol.py); these cover the HA wiring on top of it -- entity
creation (unique ids must stay stable across refactors, or users lose entity
history), the write actions behind buttons/climate/datetime/services, and
setup/unload of the gateway connection.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.ariston_local.clock import to_device as _device_time
from custom_components.ariston_local.const import DOMAIN
from custom_components.ariston_local.limits import Limits

MAC = "AABBCCDDEEFF"
GATEWAY = "custom_components.ariston_local.AristonGateway"

# Every entity the integration creates with all three zones active. A change to
# this list renames entities for existing installs -- only do it deliberately.
EXPECTED_UNIQUE_IDS = sorted(f"{MAC}_{key}" for key in [
    # Menu/Par parameters (menu code as read: U_ user / T_ technical)
    "T_19.1.1", "T_2.1.0", "T_4.3.0", "T_4.3.1", "T_8.2.9", "T_8.4.0",
    "T_8.0.0", "T_8.0.1", "T_8.0.2", "T_8.0.3", "T_8.0.4", "T_8.0.5",
    "T_8.0.6", "T_8.0.7", "T_8.1.0", "T_8.1.1", "T_8.1.2", "T_8.1.3",
    "T_8.2.2", "T_8.2.7", "T_8.2.8", "T_8.3.1", "T_8.3.2", "T_8.3.3", "T_4.3.4",
    "T_2.4.1", "T_4.2.2", "T_4.2.3", "T_4.2.5",
    "U_3", "U_6.16.6", "U_6.16.7", "U_6.3.0.0", "U_6.3.0.2", "U_6.3.0.4",
    "U_6.3.1.0.0", "U_6.3.1.0.1", "U_6.3.1.1.0", "U_6.3.1.1.1",
    "U_6.3.1.2.0", "U_6.3.1.2.1", "U_6.9.0", "U_6.9.5.0", "U_6.9.5.1",
    # climate, override, holiday
    "climate_zone1", "override_hours",
    "override_z1", "override_z2", "override_z3",
    "clear_override_z1", "clear_override_z2", "clear_override_z3",
    "holiday", "holiday_until", "clear_holiday",
    # energy and time programs
    "energy_heating_month", "energy_dhw_month",
    "energy_heating_year", "energy_dhw_year",
    "energy_heating_total", "energy_dhw_total",
    "tprog_1", "tprog_7",
])


class FakeGateway:
    """Stands in for AristonGateway: canned reads, records every write."""

    instances: list["FakeGateway"] = []

    def __init__(self, host, port, mac, **kwargs):
        self.calls: list[tuple] = []
        self.on_identity = kwargs.get("on_identity")
        self.reads = 0                      # Menu/Par polls
        self.holds: dict[int, dict] = {}    # zone -> active Func/Der hold
        self.holiday = {"mode": 1, "end": 0}
        # Stat/cWh: idx 1 = 24 two-hour blocks (newest last), 2 = days, 4 = months
        self.stats = {(6, 1): [0] * 24, (9, 1): [0] * 23 + [605],
                      (6, 2): [1000, 2000], (9, 2): [500],
                      (6, 4): [3000, 4000], (9, 4): [700]}
        self.stats_fail = False
        self.limits: dict[str, Limits] = {}  # what the device accepts per code
        self.values: dict[str, int] = {}    # per-code reads, default 200 below
        FakeGateway.instances.append(self)

    # lifecycle
    def connect(self, timeout=10):
        self.calls.append(("connect",))

    def disconnect(self):
        self.calls.append(("disconnect",))

    # reads
    def read(self, codes, timeout=8):
        self.reads += 1
        # setpoints decode to 20.0 °C unless a test sets the code
        return {code: self.values.get(code, 200) for code in codes}

    def read_stats(self, timeout=8):
        if self.stats_fail:
            raise TimeoutError("no Stat/cWh reply")
        return {key: list(values) for key, values in self.stats.items()}

    def read_override(self, zone=1, timeout=8):
        return self.holds.get(
            zone, {"zone": zone, "enabled": False, "temp": None, "end": None})

    def read_time_program(self, prog_id, timeout=8):
        return {"id": prog_id, "slot_minutes": 15, "comfort": 20.0, "eco": 16.0,
                "profiles": [{"days": [1, 2, 3, 4, 5],
                              "windows": [["06:30", "08:30"]]}]}

    def read_special_function(self, timeout=8):
        return dict(self.holiday)

    # writes
    def write(self, code, raw, timeout=8):
        self.calls.append(("write", code, raw))
        return 200

    def set_override(self, zone, temp_c, end_epoch, timeout=8):
        self.calls.append(("set_override", zone, temp_c))
        self.override_end = end_epoch
        self.holds[zone] = {"zone": zone, "enabled": True, "temp": temp_c,
                            "end": end_epoch}
        return 200

    def clear_override(self, zone, timeout=8):
        self.calls.append(("clear_override", zone))
        self.holds.pop(zone, None)
        return 200

    def set_holiday(self, end_epoch, timeout=8):
        self.calls.append(("set_holiday", end_epoch))
        self.holiday = {"mode": 4, "end": end_epoch}
        return 200

    def clear_holiday(self, timeout=8):
        self.calls.append(("clear_holiday",))
        self.holiday = {"mode": 1, "end": 0}
        return 200

    def set_time_program(self, prog_id, *, comfort=None, eco=None, profiles=None,
                         timeout=8, verify=True):
        self.calls.append(("set_time_program", prog_id, comfort, eco))
        return 200


@pytest.fixture
def fake_gateway():
    FakeGateway.instances.clear()
    with patch(GATEWAY, FakeGateway):
        yield FakeGateway


async def _setup(hass, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, title=f"Ariston {MAC}",
        data={"host": "127.0.0.1", "port": 8883, "mac": MAC},
        options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, FakeGateway.instances[-1]


def _entity_id(hass, entry, unique_id):
    reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(reg, entry.entry_id):
        if ent.unique_id == unique_id:
            return ent.entity_id
    raise AssertionError(f"no entity with unique_id {unique_id}")


async def test_unique_ids_are_stable(hass, fake_gateway):
    entry, _ = await _setup(hass)
    reg = er.async_get(hass)
    uids = sorted(e.unique_id for e in
                  er.async_entries_for_config_entry(reg, entry.entry_id))
    assert uids == EXPECTED_UNIQUE_IDS


async def test_single_zone_drops_zone_2_3_entities(hass, fake_gateway):
    entry, _ = await _setup(hass, options={"active_zones": [1]})
    reg = er.async_get(hass)
    uids = {e.unique_id for e in
            er.async_entries_for_config_entry(reg, entry.entry_id)}
    assert f"{MAC}_override_z1" in uids
    assert not {f"{MAC}_override_z2", f"{MAC}_clear_override_z3"} & uids


async def test_energy_sensors(hass, fake_gateway):
    entry, _ = await _setup(hass)
    month = hass.states.get(_entity_id(hass, entry, f"{MAC}_energy_heating_month"))
    total = hass.states.get(_entity_id(hass, entry, f"{MAC}_energy_heating_total"))
    assert float(month.state) == 3.0          # 1000 + 2000 Wh
    assert float(total.state) == 0.0          # first reading is the baseline
    assert total.attributes["state_class"] == "total_increasing"
    assert "state_class" not in month.attributes


async def test_energy_total_counts_the_two_hour_blocks(hass, fake_gateway):
    entry, gw = await _setup(hass)
    total_id = _entity_id(hass, entry, f"{MAC}_energy_dhw_total")
    stats = entry.runtime_data.stats
    value = lambda: float(hass.states.get(total_id).state)  # noqa: E731
    assert value() == 0.0                         # first window is a baseline

    gw.stats[(9, 1)][-1] += 2008                  # a shower in the open block
    await stats.async_refresh()
    await hass.async_block_till_done()
    assert value() == 2.008

    gw.stats_fail = True                          # a failed poll re-notifies
    await stats.async_refresh()                   # listeners with the old data:
    gw.stats_fail = False                         # it must not be counted twice
    await stats.async_refresh()
    await hass.async_block_till_done()
    assert value() == 2.008

    # a reload keeps the total *and* the window, so nothing is re-counted
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gw = FakeGateway.instances[-1]
    gw.stats[(9, 1)] = [0] * 23 + [605 + 2008]    # same window as before reload
    await entry.runtime_data.stats.async_refresh()
    await hass.async_block_till_done()
    assert value() == 2.008
    gw.stats[(9, 1)][-1] += 400
    await entry.runtime_data.stats.async_refresh()
    await hass.async_block_till_done()
    assert value() == 2.408


async def test_device_limits_bound_the_entities(hass, fake_gateway):
    entry, gw = await _setup(hass)
    flow = _entity_id(hass, entry, f"{MAC}_U_6.3.0.0")
    comfort = _entity_id(hass, entry, f"{MAC}_U_6.3.1.0.0")
    season = _entity_id(hass, entry, f"{MAC}_U_3")

    def bounds(entity_id):
        attrs = hass.states.get(entity_id).attributes
        return attrs["min"], attrs["max"]

    assert bounds(flow) == (20, 80)                     # nothing reported: catalog
    assert hass.states.get(season).attributes["options"] == [
        "Summer", "Winter", "Heating only", "Off"]

    gw.limits = {"U_6.3.0.0": Limits(300, 750),
                 "U_6.3.1.0.0": Limits(-32768, 32767),  # = no limit
                 "U_3": Limits(0, 5, frozenset({0, 1}))}
    gw.values.update({"U_6.3.0.0": 500, "U_3": 5})
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert bounds(flow) == (30, 75)
    assert bounds(comfort) == (10, 30)
    # the current value stays listed even if it can't be chosen again
    assert hass.states.get(season).attributes["options"] == ["Summer", "Winter", "Off"]

    with pytest.raises(ServiceValidationError):         # refused before any write
        await hass.services.async_call(
            "number", "set_value", {"entity_id": flow, "value": 78}, blocking=True)
    assert not [c for c in gw.calls if c[0] == "write"]


async def test_real_client_collects_limits_with_a_read():
    from custom_components.ariston_local.gateway import AristonGateway

    gw = AristonGateway("127.0.0.1", 8883, MAC)
    reply = {"metrics": {"response.code": 200, "U_3": 1}, "body": "0a0a0a03555f331805220127"}
    with patch.object(gw, "_request", return_value=reply):
        assert gw.read(["U_3"]) == {"U_3": 1}
        assert gw.limits["U_3"].allowed == {0, 1, 2, 5}
        reply["body"] = "not hex"                       # must not fail the read
        assert gw.read(["U_3"]) == {"U_3": 1}
    assert gw.limits["U_3"].max == 5                    # last good ones are kept


def test_critical_write_is_refused_before_sending():
    from custom_components.ariston_local.critical import CriticalWriteError
    from custom_components.ariston_local.gateway import AristonGateway

    gw = AristonGateway("127.0.0.1", 8883, MAC)
    with patch.object(gw, "_request") as request:
        for code in ("U_2.3.1", "T_2.2.0", "U_2.8.0"):
            with pytest.raises(CriticalWriteError):
                gw.write(code, 50)
        request.assert_not_called()


def test_busy_reply_is_retried():
    """A 500 carries no values: retry, and never pass it off as a good read."""
    from custom_components.ariston_local.gateway import AristonGateway

    gw = AristonGateway("127.0.0.1", 8883, MAC)
    busy = {"metrics": {"response.code": 500}}
    ok = {"metrics": {"response.code": 200, "U_3": 1}}
    with patch("custom_components.ariston_local.gateway.time.sleep"):
        with patch.object(gw, "_request", side_effect=[busy, ok]):
            assert gw.read(["U_3"]) == {"U_3": 1}
        with patch.object(gw, "_request", return_value=busy), \
                pytest.raises(RuntimeError, match="500"):
            gw.read(["U_3"])


async def test_slow_codes_are_read_less_often(hass, fake_gateway):
    entry, gw = await _setup(hass)
    coordinator = entry.runtime_data.coordinator
    gw.values.update({"T_8.1.0": 3417, "T_8.3.1": 519})
    await coordinator.async_refresh()
    assert coordinator.data["T_8.3.1"] == 519
    assert coordinator.data["T_8.1.0"] == 200       # kept from the setup read
    coordinator._slow_due = 0
    await coordinator.async_refresh()
    assert coordinator.data["T_8.1.0"] == 3417

    # a failed slow read keeps the last values and doesn't fail the poll
    coordinator._slow_due = 0
    read = gw.read
    def fail_slow(codes, timeout=8):
        if "T_8.1.0" in codes:
            raise RuntimeError("busy")
        return read(codes)
    with patch.object(gw, "read", fail_slow):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data["T_8.1.0"] == 3417
    assert coordinator._slow_due == 0               # so the next poll tries again


async def test_boiler_counters(hass, fake_gateway):
    entry, gw = await _setup(hass)
    gw.values.update({"T_8.1.0": 3417, "T_8.1.3": 39892, "T_8.1.1": 32767})
    entry.runtime_data.coordinator._slow_due = 0
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    hours = hass.states.get(_entity_id(hass, entry, f"{MAC}_T_8.1.0"))
    assert (hours.state, hours.attributes["unit_of_measurement"]) == ("3417", "h")
    assert hours.attributes["state_class"] == "total_increasing"
    ignitions = hass.states.get(_entity_id(hass, entry, f"{MAC}_T_8.1.3"))
    assert ignitions.state == "39892"
    # the device's not-available sentinel is unknown, not text in a numeric sensor
    dhw = hass.states.get(_entity_id(hass, entry, f"{MAC}_T_8.1.1"))
    assert dhw.state == "unknown"


async def test_boiler_status_and_settings(hass, fake_gateway):
    entry, gw = await _setup(hass)

    async def read(**values):
        gw.values.update({code.replace("_", ".").replace("T.", "T_"): raw
                          for code, raw in values.items()})
        entry.runtime_data.coordinator._slow_due = 0
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        return lambda key: hass.states.get(_entity_id(hass, entry, f"{MAC}_{key}"))

    state = await read(T_8_3_1=519, T_8_3_2=32767, T_4_3_4=1, T_4_2_2=140,
                       T_4_2_3=50, T_2_4_1=6, T_8_2_2=3592, T_8_2_7=69, T_8_2_8=154)
    assert state("T_8.3.1").state == "51.9"
    assert state("T_8.3.2").state == "unknown"
    assert state("T_4.3.4").state == "on"
    assert state("T_4.2.2").state == "1.4"
    assert state("T_4.2.3").state == "5.0"
    assert state("T_2.4.1").state == "0.6"
    assert state("T_8.2.8").state == "15.4"
    assert (state("T_8.2.2").state, state("T_8.2.7").state) == ("3592", "69")
    assert state("T_8.2.2").attributes["state_class"] == "measurement"
    # not available: unknown, not "N/A" and not "on"
    state = await read(T_4_2_2=32767, T_4_3_4=32767)
    assert state("T_4.2.2").state == state("T_4.3.4").state == "unknown"


async def test_gateway_identity_is_kept_on_the_device(hass, fake_gateway):
    entry, gw = await _setup(hass)

    def device():
        (dev,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        return dev

    name = device().name
    assert device().sw_version is None      # nothing until the gateway connects
    # delivered from the MQTT thread, like the real client does
    await hass.async_add_executor_job(gw.on_identity, {
        "model": "REM4_OT_ZB", "serial_number": "SERIAL", "sw_version": "105.15.15b"})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    dev = device()                          # survives a reload with no new message
    assert (dev.model, dev.serial_number, dev.sw_version, dev.name) == (
        "REM4_OT_ZB", "SERIAL", "105.15.15b", name)


async def test_real_client_reads_the_birth_message():
    # (imported here: the fixture patches the name in the package, not this class)
    from custom_components.ariston_local import kura
    from custom_components.ariston_local.gateway import AristonGateway

    seen = []
    gw = AristonGateway("127.0.0.1", 8883, MAC, on_identity=seen.append)
    payload = kura.encode_payload({"display_name": "REM4_OT_ZB", "model_name": "N/A"})
    topic = f"$EDC/ari/{MAC}/MQTT/BIRTH"
    gw._on_message(None, None, SimpleNamespace(topic=topic, payload=payload))
    gw._on_message(None, None, SimpleNamespace(topic=topic, payload=b"\xff\xff"))
    assert seen == [{"model": "REM4_OT_ZB"}]


async def test_buttons(hass, fake_gateway):
    entry, gw = await _setup(hass)
    for uid in ("clear_holiday", "clear_override_z2"):
        await hass.services.async_call(
            "button", "press",
            {"entity_id": _entity_id(hass, entry, f"{MAC}_{uid}")}, blocking=True)
    assert ("clear_holiday",) in gw.calls
    assert ("clear_override", 2) in gw.calls


async def test_climate_hold_uses_override_duration(hass, fake_gateway):
    entry, gw = await _setup(hass)
    await hass.services.async_call(
        "number", "set_value",
        {"entity_id": _entity_id(hass, entry, f"{MAC}_override_hours"), "value": 5},
        blocking=True)
    climate = _entity_id(hass, entry, f"{MAC}_climate_zone1")
    before = dt_util.now()
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": climate, "temperature": 21},
        blocking=True)
    assert ("set_override", 1, 21.0) in gw.calls
    assert abs(gw.override_end - _device_time(before + timedelta(hours=5))) < 60

    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "auto"},
        blocking=True)
    assert ("write", "U_0.0", 3) in gw.calls       # zone 1 → Chauffage programmé
    assert ("clear_override", 1) in gw.calls       # back on the schedule now


async def test_climate_shows_a_zone_turned_off_elsewhere(hass, fake_gateway):
    entry, gw = await _setup(hass)
    climate = _entity_id(hass, entry, f"{MAC}_climate_zone1")
    gw.values["U_0.0"] = 3
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(climate)
    assert state.state == "auto"
    assert "off" not in state.attributes["hvac_modes"]  # not offered as a choice

    gw.values["U_0.0"] = 0                              # e.g. system_mode off over Zigbee
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(climate)
    assert state.state == "off"
    assert "off" in state.attributes["hvac_modes"]
    assert state.attributes["hvac_action"] == "off"

    await hass.services.async_call(                     # can be brought back from here
        "climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "auto"},
        blocking=True)
    assert ("write", "U_0.0", 3) in gw.calls


async def test_holiday_datetime(hass, fake_gateway):
    await hass.config.async_set_time_zone("Europe/Paris")
    entry, gw = await _setup(hass)
    holiday = _entity_id(hass, entry, f"{MAC}_holiday_until")
    until = datetime(2030, 1, 15, 22, 59, tzinfo=timezone.utc)  # 23:59 in Paris
    await hass.services.async_call(
        "datetime", "set_value",
        {"entity_id": holiday, "datetime": until.isoformat()}, blocking=True)
    device_time = int(datetime(2030, 1, 15, 23, 59, tzinfo=timezone.utc).timestamp())
    assert ("set_holiday", device_time) in gw.calls
    await hass.async_block_till_done()
    assert dt_util.parse_datetime(hass.states.get(holiday).state) == until


async def test_override_until_is_the_real_end_time(hass, fake_gateway):
    await hass.config.async_set_time_zone("Europe/Paris")
    entry, gw = await _setup(hass)
    # The gateway's reply to a 19 °C hold that ended at 16:18 in Paris.
    gw.holds = {1: {"zone": 1, "enabled": True, "temp": 19.0, "end": 1793809080}}
    await entry.runtime_data.override.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(_entity_id(hass, entry, f"{MAC}_override_z1"))
    assert dt_util.parse_datetime(state.attributes["until"]) == datetime(
        2026, 11, 4, 15, 18, tzinfo=timezone.utc)


async def test_services(hass, fake_gateway):
    await hass.config.async_set_time_zone("Europe/Paris")
    _, gw = await _setup(hass)
    until = datetime(2030, 7, 1, 10, 0, tzinfo=timezone.utc)  # 12:00 in Paris
    device_time = int(datetime(2030, 7, 1, 12, 0, tzinfo=timezone.utc).timestamp())
    for service, data in [
        ("set_override", {"zone": 2, "temperature": 19}),
        ("clear_override", {"zone": 2}),
        ("set_holiday", {"until": until.isoformat()}),
        ("clear_holiday", {}),
        ("set_time_program", {"id": 1, "comfort": 20.5}),
    ]:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
    assert ("set_override", 2, 19.0) in gw.calls
    assert ("clear_override", 2) in gw.calls
    assert ("set_holiday", device_time) in gw.calls
    assert ("clear_holiday",) in gw.calls
    assert ("set_time_program", 1, 20.5, None) in gw.calls


async def test_climate_shows_hold_target_immediately(hass, fake_gateway):
    """The hold's temperature shows before the active-setpoint read catches up."""
    entry, gw = await _setup(hass)
    climate = _entity_id(hass, entry, f"{MAC}_climate_zone1")
    assert hass.states.get(climate).attributes["temperature"] == 20.0
    await hass.services.async_call(
        DOMAIN, "set_override", {"zone": 1, "temperature": 22.5}, blocking=True)
    await hass.async_block_till_done()
    # the fake's T_ setpoint still reads 20.0; the hold (Func/Der) says 22.5
    assert hass.states.get(climate).attributes["temperature"] == 22.5

    # holiday takes precedence over a hold: back to the boiler's setpoint read
    await hass.services.async_call(
        DOMAIN, "set_holiday", {"until": (datetime.now(timezone.utc)
                                          + timedelta(days=1)).isoformat()},
        blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(climate).attributes["temperature"] == 20.0


async def test_writes_refresh_again_as_the_boiler_settles(hass, fake_gateway):
    entry, gw = await _setup(hass)
    before = gw.reads
    await hass.services.async_call(DOMAIN, "clear_holiday", {}, blocking=True)
    await hass.async_block_till_done()
    assert gw.reads == before + 1          # holiday now re-reads the setpoint too
    for delay in (5, 15):                  # const.SETTLE_REFRESH_DELAYS
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=delay + 1))
        await hass.async_block_till_done()
    assert gw.reads == before + 3


async def test_unload_cancels_pending_refreshes(hass, fake_gateway):
    entry, gw = await _setup(hass)
    await hass.services.async_call(
        DOMAIN, "clear_override", {"zone": 1}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    reads = gw.reads
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done()
    assert gw.reads == reads               # nothing polls a disconnected gateway


async def test_unload_disconnects(hass, fake_gateway):
    entry, gw = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert ("disconnect",) in gw.calls


async def test_failed_first_poll_releases_the_connection(hass, fake_gateway):
    """A setup retry must not leave the previous MQTT client running."""
    def failing_read(self, codes, timeout=8):
        raise TimeoutError("no reply")

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=MAC,
        data={"host": "127.0.0.1", "port": 8883, "mac": MAC})
    entry.add_to_hass(hass)
    with patch.object(FakeGateway, "read", failing_read):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert ("disconnect",) in FakeGateway.instances[-1].calls
