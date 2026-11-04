"""Convert between real datetimes and the device's timestamps.

The device's end times (Func/Der, Func/SpecF) look like Unix seconds but hold the
local wall clock: 17:00 in Paris is stored as 17:00 UTC. Measured in CET: holds
ended one hour before the end time read as Unix seconds (docs/06). The energy
blocks follow the local clock in the same way.
"""
from __future__ import annotations

from datetime import datetime, timezone, tzinfo


def to_device(when: datetime) -> int:
    """The device timestamp for an aware datetime, using its UTC offset."""
    offset = when.utcoffset()
    return int(when.timestamp() + (offset.total_seconds() if offset else 0))


def from_device(value: int, tz: tzinfo) -> datetime:
    """The datetime for a device timestamp, given the device's time zone."""
    return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=tz)
