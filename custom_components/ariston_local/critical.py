"""Boiler parameters that must never be written over MQTT (stdlib only).

Taken from the installation manual of the Chaffoteaux Urbia / Serelia Green Link
boilers, whose three-digit parameter numbers are the menu codes (231 = 2.3.1).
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

# menu -> (what it is, why it is blocked)
BLOCKED: dict[str, tuple[str, str]] = {
    "2.0.2": ("gas type", _COMBUSTION),
    "2.2.0": ("slow ignition", _COMBUSTION),
    "2.2.3": ("floor safety thermostat selection", _FLOOR),
    "2.2.8": ("boiler version", _SERVICE),
    "2.2.9": ("boiler power version", _SERVICE),
    "2.3.1": ("maximum adjustable heating power", _COMBUSTION),
    "2.3.2": ("maximum DHW power", _COMBUSTION),
    "2.3.3": ("minimum power", _COMBUSTION),
    "2.3.4": ("maximum heating power", _COMBUSTION),
    "2.4.7": ("pressure detection type", _SERVICE),
    "4.2.0": ("zone 1 temperature range", _FLOOR),
    "4.2.5": ("zone 1 maximum flow temperature", _FLOOR),
    "5.2.0": ("zone 2 temperature range", _FLOOR),
    "5.2.5": ("zone 2 maximum flow temperature", _FLOOR),
    "6.2.0": ("zone 3 temperature range", _FLOOR),
    "6.2.5": ("zone 3 maximum flow temperature", _FLOOR),
}

# Whole submenus: the entry itself and everything below it.
BLOCKED_MENUS: dict[str, tuple[str, str]] = {
    "2.6": ("manual control of the pump, fan and diverter valve", _MANUAL_CONTROL),
    "2.7": ("combustion test, purge and calibration", _MANUAL_CONTROL),
    "2.8": ("factory reset of the boiler settings",
            "it would erase the settings made for this installation"),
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
