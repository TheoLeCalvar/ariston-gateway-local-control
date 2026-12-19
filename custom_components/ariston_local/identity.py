"""The gateway's self-description, from its MQTT/BIRTH message (stdlib only).

The gateway publishes a Kura birth certificate each time it connects to the
broker. It can't be asked for one and the broker doesn't retain it, so it is
only seen if a client is listening at that moment.
"""
from __future__ import annotations

# what the gateway sends for a field it has no value for
_EMPTY = ("", "N/A")


def parse_birth(payload: dict) -> dict[str, str]:
    """Device-registry fields from a decoded BIRTH payload (kura.decode_payload).

    Returns any of `model`, `serial_number` and `sw_version`; fields the gateway
    leaves empty are omitted, so they never overwrite a known value."""
    metrics = payload.get("metrics") or {}

    def text(name: str) -> str | None:
        value = str((metrics.get(name) or {}).get("value") or "").strip()
        return None if value in _EMPTY else value

    firmware = text("firmware_version")
    # the Zigbee radio's firmware comes as a generic name/value attribute pair
    if firmware and text("custom_attribute1") == "ZB_FwVer" and text("custom_attribute2"):
        firmware = f"{firmware} (Zigbee {text('custom_attribute2')})"
    # model_name is "N/A" on the REM4; the model is in display_name
    fields = {"model": text("model_name") or text("display_name"),
              "serial_number": text("serial_number"),
              "sw_version": firmware}
    return {key: value for key, value in fields.items() if value}
