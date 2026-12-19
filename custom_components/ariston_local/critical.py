"""Boiler parameters that must never be written over MQTT (stdlib only).

Taken from the installation manual of the Chaffoteaux Urbia / Serelia Green Link
boilers, whose three-digit parameter numbers are the menu codes (231 = 2.3.1),
and from the menu table of the Chaffoteaux Expert Control thermostat, which also
covers solar, multizone, hybrid and heat pump systems.
Changing these calls for a technician at the boiler: several require redoing the
combustion adjustment with a flue gas analyser.

`check_write` is called on the only two paths that can write to the gateway:
AristonGateway._put (the integration) and kura_client.send_request (the tools).
There is deliberately no way to switch it off. The list is code rather than part
of menu_params.json so that a missing or broken data file can't disable it.
"""
from __future__ import annotations

import re

_COMBUSTION = "the manual requires redoing the combustion adjustment after changing it"
_SERVICE = "reserved for after-sales service, when replacing the main board"
_MANUAL_CONTROL = "drives the boiler's parts by hand, bypassing its regulation"
_FLOOR = "protects underfloor heating from water that is too hot"
_HARDWARE = "describes the hardware the boiler is built with"
_FILLING = "lets water into the heating circuit, which needs someone at the boiler"
_RESET = "it would erase the settings made for this installation"
_HISTORY = "erases what a technician needs to see"
_CONNECTION = "it could cut the gateway off, with no way to undo it from here"

# menu -> (what it is, why it is blocked)
BLOCKED: dict[str, tuple[str, str]] = {
    "2.0.2": ("gas type", _COMBUSTION),
    "2.2.0": ("slow ignition", _COMBUSTION),
    "2.2.3": ("floor safety thermostat selection", _FLOOR),
    "2.2.6": ("conventional boiler type", _HARDWARE),
    "2.2.7": ("hybrid boiler", _HARDWARE),
    "2.2.8": ("boiler version", _SERVICE),
    "2.2.9": ("boiler power version", _SERVICE),
    "2.3.0": ("absolute maximum heating power", _COMBUSTION),
    "2.3.1": ("maximum adjustable heating power", _COMBUSTION),
    "2.3.2": ("maximum DHW power", _COMBUSTION),
    "2.3.3": ("minimum power", _COMBUSTION),
    "2.3.4": ("maximum heating power", _COMBUSTION),
    "2.4.7": ("pressure detection type", _SERVICE),
    "2.4.8": ("semi-automatic filling", _FILLING),
    "3.8.1": ("solar error history reset", _HISTORY),
    "4.2.0": ("zone 1 temperature range", _FLOOR),
    "4.2.5": ("zone 1 maximum flow temperature", _FLOOR),
    "5.2.0": ("zone 2 temperature range", _FLOOR),
    "5.2.5": ("zone 2 maximum flow temperature", _FLOOR),
    "6.2.0": ("zone 3 temperature range", _FLOOR),
    "6.2.5": ("zone 3 maximum flow temperature", _FLOOR),
    "6.16.0": ("connectivity", _CONNECTION),
    "7.8.1": ("multizone error history reset", _HISTORY),
    "7.8.3": ("multizone error history reset", _HISTORY),
    "8.5.2": ("maintenance warning reset", _HISTORY),
    "8.6.1": ("boiler error history reset", _HISTORY),
    "9.14.1": ("hybrid error history reset", _HISTORY),
    "14.2.0": ("zone 4 temperature range", _FLOOR),
    "14.2.5": ("zone 4 maximum flow temperature", _FLOOR),
    "15.2.0": ("zone 5 temperature range", _FLOOR),
    "15.2.5": ("zone 5 maximum flow temperature", _FLOOR),
    "16.2.0": ("zone 6 temperature range", _FLOOR),
    "16.2.5": ("zone 6 maximum flow temperature", _FLOOR),
    "17.16.1": ("heat pump error history reset", _HISTORY),
}

# Whole submenus: the entry itself and everything below it.
BLOCKED_MENUS: dict[str, tuple[str, str]] = {
    "2.6": ("manual control of the pump, fan and diverter valve", _MANUAL_CONTROL),
    "2.7": ("combustion test, purge and calibration", _MANUAL_CONTROL),
    "2.8": ("factory reset of the boiler settings", _RESET),
    "3.4": ("manual control of the solar system", _MANUAL_CONTROL),
    "3.9": ("factory reset of the solar settings", _RESET),
    "7.1": ("manual control of the multizone module", _MANUAL_CONTROL),
    "7.4": ("manual control of the second multizone module", _MANUAL_CONTROL),
    "7.9": ("factory reset of the multizone modules", _RESET),
    "9.6": ("manual control of the hybrid system", _MANUAL_CONTROL),
    "9.7": ("hybrid system purge and floor drying", _MANUAL_CONTROL),
    "9.15": ("factory reset of the hybrid system", _RESET),
    "10.1": ("manual control of the fresh water station", _MANUAL_CONTROL),
    "11.0": ("multifunction board role and manual control", _MANUAL_CONTROL),
    "17.6": ("manual control of the heat pump", _MANUAL_CONTROL),
    "17.7": ("manual control of the heat pump", _MANUAL_CONTROL),
    "17.8": ("heat pump purge, floor drying and refrigerant recovery", _MANUAL_CONTROL),
    "17.17": ("heat pump resets", _RESET),
    "19.0": ("Wi-Fi configuration", _CONNECTION),
    "19.2": ("gateway factory reset", _CONNECTION),
}

# U_2.3.1, T_2.3.1, C_U_2.3.1... anywhere in a name, a value or a body.
_CODE = re.compile(r"[UT]_(\d+(?:\.\d+)*)", re.IGNORECASE)


class CriticalWriteError(ValueError):
    """A write to a blocked parameter was refused; nothing was sent."""


def blocked(menu: str) -> tuple[str, str] | None:
    """(what, why) if a menu number must not be written, else None."""
    parts = [str(int(p)) for p in menu.split(".")]  # 2.03.1 is 2.3.1
    menu = ".".join(parts)
    return BLOCKED.get(menu) or BLOCKED_MENUS.get(".".join(parts[:2]))


def check_write(resource: str, metrics: dict, body: bytes | None = None) -> None:
    """Raise CriticalWriteError if a PUT or EXEC mentions a blocked parameter.

    The code can be in the resource, a metric's name, a text value or the body."""
    texts = [resource, (body or b"").decode("latin-1")]
    for name, value in metrics.items():
        if isinstance(value, tuple):  # (type, value)
            value = value[-1]
        if isinstance(value, bytes):
            value = value.decode("latin-1")
        texts += [str(name), str(value)]
    for text in texts:
        for match in _CODE.finditer(text):
            found = blocked(match[1])
            if found:
                raise CriticalWriteError(
                    f"refusing to write {match[0]} ({found[0]}): {found[1]}")
