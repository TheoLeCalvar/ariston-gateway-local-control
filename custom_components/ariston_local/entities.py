"""Entity catalog: which Menu/Par codes become which Home Assistant entities.

Data-driven so the platforms stay tiny and the map is the single source of truth.
Each entry references a menu number; the code sent is U_<menu>. Only parameters
confirmed on-device (see docs/05) are exposed. Extend as you map more.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class NumberSpec:
    menu: str
    name: str
    min: float
    max: float
    step: float
    unit: str = "°C"
    zone: int | None = None  # None = not zone-specific (always shown)


@dataclass(frozen=True)
class SelectSpec:
    menu: str
    name: str
    # option label -> raw value; raw value -> label is derived
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SwitchSpec:
    menu: str
    name: str


@dataclass(frozen=True)
class ClimateSpec:
    zone: int
    name: str
    temp_menu: str       # T_ live room temperature
    setpoint_menu: str   # T_ live active setpoint (reflects schedule or override)
    mode_menu: str       # U_ zone mode (0 = off, 2 = Manuel, 3 = Chauffage programmé)
    min_temp: float = 10.0
    max_temp: float = 30.0
    step: float = 0.5


@dataclass(frozen=True)
class SensorSpec:
    menu: str
    name: str
    unit: str | None = None
    prefix: str = "U_"  # T_ for technical/live reads, U_ for user values
    device_class: str | None = None
    zone: int | None = None  # None = not zone-specific (always shown)
    measurement: bool = False  # keep statistics; implied by a device_class
    counter: bool = False  # lifetime counter: total_increasing, diagnostic
    diagnostic: bool = False  # installer setting, shown read-only
    icon: str | None = None


@dataclass(frozen=True)
class BinarySpec:
    menu: str
    name: str
    prefix: str = "T_"
    device_class: str | None = None
    zone: int | None = None  # None = not zone-specific (always shown)


# Writable setpoints (°C, x10 scaling handled via menu.py)
NUMBERS = [
    NumberSpec("6.3.1.0.0", "Zone 1 comfort setpoint", 10, 30, 0.5, zone=1),
    NumberSpec("6.3.1.0.1", "Zone 1 eco setpoint", 10, 30, 0.5, zone=1),
    NumberSpec("6.3.1.1.0", "Zone 2 comfort setpoint", 10, 30, 0.5, zone=2),
    NumberSpec("6.3.1.1.1", "Zone 2 eco setpoint", 10, 30, 0.5, zone=2),
    NumberSpec("6.3.1.2.0", "Zone 3 comfort setpoint", 10, 30, 0.5, zone=3),
    NumberSpec("6.3.1.2.1", "Zone 3 eco setpoint", 10, 30, 0.5, zone=3),
    NumberSpec("6.3.0.0", "Zone 1 flow setpoint", 20, 80, 1, zone=1),
    NumberSpec("6.3.0.2", "Zone 2 flow setpoint", 20, 80, 1, zone=2),
    NumberSpec("6.3.0.4", "Zone 3 flow setpoint", 20, 80, 1, zone=3),
    NumberSpec("6.9.0", "DHW comfort setpoint", 40, 65, 1),  # device bounds (SystemState)
]

# Mode selector. All labels confirmed byte-for-byte from a capture (see docs/05):
# the app wrote 0=Été, 1=Hiver, 2=chauffage seul, 5=arrêt.
SELECTS = [
    SelectSpec("3", "Season mode", {
        "Summer": 0, "Winter": 1, "Heating only": 2, "Off": 5}),
]

# On/off toggles (NOT 6.16.0 connectivity -- disabling it can cut the gateway off)
SWITCHES = [
    SwitchSpec("6.9.5.0", "Anti-legionella"),
    SwitchSpec("6.16.6", "Internet time"),
    SwitchSpec("6.16.7", "Internet weather"),
]

# Read-only values. The T_ (technical) reads are live measurements confirmed from
# a capture (see docs/05): T_4.3.0 drifts ~20°C (room temp), T_4.3.1 tracked the
# 18° override. The menu 2, 4 and 8 meanings are from the boiler's own
# installation manual, whose parameter numbers are the menu codes (231 = 2.3.1).
SENSORS = [
    SensorSpec("6.9.5.1", "Anti-legionella frequency", "h"),
    SensorSpec("4.3.0", "Zone 1 temperature", "°C", prefix="T_",
               device_class="temperature", zone=1),
    SensorSpec("4.3.1", "Zone 1 active setpoint", "°C", prefix="T_",
               device_class="temperature", zone=1),
    SensorSpec("8.4.0", "DHW storage temperature", "°C", prefix="T_",
               device_class="temperature"),
    SensorSpec("19.1.1", "Wi-Fi signal", prefix="T_"),
    SensorSpec("8.2.9", "Heating water pressure", "bar", prefix="T_",
               device_class="pressure"),
    SensorSpec("8.3.1", "Heating flow temperature", "°C", prefix="T_",
               device_class="temperature"),
    SensorSpec("8.3.2", "Heating return temperature", "°C", prefix="T_",
               device_class="temperature"),
    # The heat exchanger side, so it only means something while a tap is open.
    SensorSpec("8.3.3", "DHW outlet temperature", "°C", prefix="T_",
               device_class="temperature"),
    # Followed through a whole burner run on 2026-12-19 (docs/05); 0 when idle.
    SensorSpec("8.2.8", "Burner power", "kW", prefix="T_", device_class="power"),
    SensorSpec("8.2.2", "Fan speed", "rpm", prefix="T_", measurement=True,
               icon="mdi:fan"),
    SensorSpec("8.2.7", "Pump modulation", "%", prefix="T_", measurement=True,
               icon="mdi:pump"),
    # Installer settings, read-only on purpose: they are set once for the
    # installation, at the boiler or by a technician.
    SensorSpec("4.2.2", "Zone 1 heating curve slope", prefix="T_", zone=1,
               diagnostic=True, icon="mdi:chart-bell-curve-cumulative"),
    SensorSpec("4.2.3", "Zone 1 heating curve offset", "°C", prefix="T_", zone=1,
               diagnostic=True, icon="mdi:arrow-up-down"),
    SensorSpec("4.2.5", "Zone 1 maximum flow temperature", "°C", prefix="T_",
               device_class="temperature", zone=1, diagnostic=True),
    SensorSpec("2.4.1", "Low pressure alert threshold", "bar", prefix="T_",
               device_class="pressure", diagnostic=True),
    # The boiler's own lifetime counters (menus 8.0 and 8.1). The boiler's
    # screen shows them in tens; the raw values here are whole hours and counts
    # (see docs/05).
    SensorSpec("8.0.3", "Boiler powered-on hours", "h", prefix="T_",
               device_class="duration", counter=True),
    SensorSpec("8.0.1", "Pump hours", "h", prefix="T_",
               device_class="duration", counter=True),
    SensorSpec("8.0.4", "Fan hours", "h", prefix="T_",
               device_class="duration", counter=True),
    SensorSpec("8.0.2", "Pump cycles", prefix="T_", counter=True,
               icon="mdi:pump"),
    SensorSpec("8.0.5", "Fan cycles", prefix="T_", counter=True,
               icon="mdi:fan"),
    SensorSpec("8.0.0", "Diverter valve cycles", prefix="T_", counter=True,
               icon="mdi:valve"),
    SensorSpec("8.0.6", "Flame detections (heating)", prefix="T_", counter=True,
               icon="mdi:fire"),
    SensorSpec("8.0.7", "Flame detections (DHW)", prefix="T_", counter=True,
               icon="mdi:fire"),
    SensorSpec("8.1.0", "Burner hours (heating)", "h", prefix="T_",
               device_class="duration", counter=True),
    SensorSpec("8.1.1", "Burner hours (DHW)", "h", prefix="T_",
               device_class="duration", counter=True),
    SensorSpec("8.1.2", "Flame failures", prefix="T_", counter=True,
               icon="mdi:fire-alert"),
    SensorSpec("8.1.3", "Ignition cycles", prefix="T_", counter=True,
               icon="mdi:fire"),
]

# Read-only on/off status (from the T_ technical channel), via the main poll.
BINARY_SENSORS = [
    BinarySpec("2.1.0", "Burner", prefix="T_", device_class="running"),
    BinarySpec("4.3.4", "Zone 1 heat demand", prefix="T_", zone=1),
]


# Per-zone thermostats. Only zone 1 is capture-confirmed: T_4.3.0 drifts ~20°C
# (room temp), T_4.3.1 tracked the 18° override (active setpoint), U_0.0 is the
# zone mode. Zones 2/3 await a capture of their T_ codes before being added here.
CLIMATES = [
    ClimateSpec(1, "Zone 1", "4.3.0", "4.3.1", "0.0"),
]


ALL_ZONES = (1, 2, 3)


def _zone_ok(zone, active) -> bool:
    return zone is None or zone in active


def numbers(active=ALL_ZONES):
    return [s for s in NUMBERS if _zone_ok(s.zone, active)]


def sensors(active=ALL_ZONES):
    return [s for s in SENSORS if _zone_ok(s.zone, active)]


def binary_sensors(active=ALL_ZONES):
    return [s for s in BINARY_SENSORS if _zone_ok(s.zone, active)]


def climates(active=ALL_ZONES):
    return [c for c in CLIMATES if c.zone in active]


def all_menus(active=ALL_ZONES):
    menus = set()
    for spec in numbers(active) + sensors(active) + binary_sensors(active):
        menus.add(spec.menu)
    for group in (SELECTS, SWITCHES):
        for spec in group:
            menus.add(spec.menu)
    for c in climates(active):
        menus.update((c.temp_menu, c.setpoint_menu, c.mode_menu))
    return sorted(menus)


def slow_codes(active=ALL_ZONES):
    """The part of `all_codes` that hardly changes: counters and installer
    settings. Read less often, as each batch keeps the gateway busy for seconds."""
    return sorted(f"{s.prefix}{s.menu}" for s in sensors(active)
                  if s.counter or s.diagnostic)


def all_codes(active=ALL_ZONES):
    """Every device code the coordinator must read, with the right prefix:
    U_ for writable/user params, each sensor's own prefix (T_ for live reads).
    Zones not in `active` are dropped so we neither expose nor poll them."""
    codes = {f"U_{spec.menu}" for spec in numbers(active)}
    codes |= {f"U_{spec.menu}" for group in (SELECTS, SWITCHES)
              for spec in group}
    codes |= {f"{spec.prefix}{spec.menu}" for spec in sensors(active)}
    codes |= {f"{spec.prefix}{spec.menu}" for spec in binary_sensors(active)}
    for c in climates(active):
        codes |= {f"T_{c.temp_menu}", f"T_{c.setpoint_menu}", f"U_{c.mode_menu}"}
    return sorted(codes)
