"""Issue #200: "Charge now" with the house battery (Claus 2026-12-29).

No Node-RED port -- number.ladeboks_X_lad_batteri was read by nothing. Only
"Charge now" can use it; "Charge tonight", the daily charge and solar
charging never take from the battery.

The user picks a way and a stop SoC:

- WAY_ADAPT: the charger follows what the battery can deliver, so as little
  as possible is bought -- only what the charger's 6 A need above it. At the
  stop SoC the charge ends, also with km missing.
- WAY_MAX: the car charges at "Charger max load", the battery gives what it
  can and the grid the rest. At the stop SoC it goes on from the grid.

data/charger_command.py decides (its ChargerControl keeps the order) and
grants the discharge here; data/battery_data.py then lets the battery down
to the stop SoC instead of locking it for the car (#33), and
data/battery_hold.py keeps any other car out of it. One car at a time.

This module is what those three share, and imports none of them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from ..const import DOMAIN

WAY_ADAPT = "adapt"
WAY_MAX = "max"
WAYS = (WAY_ADAPT, WAY_MAX)
# The action's way to stop using the battery for the running charge.
WAY_OFF = "off"

STOP_SOC_STEP = 5

# Why the battery can't be used now (the card greys the switch out).
BLOCK_GRID_CHARGE = "grid_charge"
BLOCK_MANUAL_MODE = "manual_mode"
BLOCK_OFF_GRID = "off_grid"
BLOCK_LOW_SOC = "low_soc"
BLOCK_UNKNOWN = "unknown"


@dataclass(frozen=True)
class CarBattery:
    """The battery may charge this charger's car down to stop_soc now."""

    charger_id: str
    stop_soc: float


_GRANTED: dict[str, CarBattery] = {}


def signal_car_battery(entry_id: str) -> str:
    """Sent when the grant changes -- battery_data and battery_hold run."""
    return f"{DOMAIN}_{entry_id}_car_battery"


def signal_car_battery_ended(entry_id: str) -> str:
    """Sent when it ends -- tonight's grid charge is planned again from the
    lower SoC."""
    return f"{DOMAIN}_{entry_id}_car_battery_ended"


def granted(entry_id: str) -> CarBattery | None:
    return _GRANTED.get(entry_id)


@callback
def async_grant(hass: HomeAssistant, entry_id: str, grant: CarBattery | None) -> None:
    previous = _GRANTED.get(entry_id)
    if grant == previous:
        return
    if grant is None:
        del _GRANTED[entry_id]
    else:
        _GRANTED[entry_id] = grant
    async_dispatcher_send(hass, signal_car_battery(entry_id))
    if grant is None:
        async_dispatcher_send(hass, signal_car_battery_ended(entry_id))


def round_up_soc(soc: float) -> int:
    """Up to the slider's nearest step."""
    return math.ceil(soc / STOP_SOC_STEP - 1e-9) * STOP_SOC_STEP


def stop_soc_range(soc: float, battery_min_soc: float) -> tuple[int, int] | None:
    """The stop SoCs that can be picked: from the battery's minimum to the
    last step below the SoC. None when there is nothing to give."""
    low = round_up_soc(battery_min_soc)
    high = (math.ceil(soc / STOP_SOC_STEP) - 1) * STOP_SOC_STEP
    return (low, high) if high >= low else None


def house_need_soc(hourly_points: list[float], battery_min_soc: float) -> float:
    """The SoC (%) the house needs now to stay above the battery's minimum
    until the next planned grid charge. hourly_points: what each hour until
    then adds (PV surplus) or takes (the house) -- battery_plan's
    SocForecast.change(). Only the lowest point counts, so PV that comes
    before it helps, and PV after it doesn't."""
    level = lowest = 0.0
    for points in hourly_points:
        level += points
        lowest = min(lowest, level)
    return min(battery_min_soc - lowest, 100.0)


def hours_until_charge(
    hour: int, today_hours: list[int], tomorrow_hours: list[int], plan_known: bool
) -> list[tuple[int, bool]]:
    """The hours (hour, is today) after this one and before the next planned
    grid charge. Without one: a day ahead when tonight's plan is made, else
    until 06 -- a charge may still be planned for the night."""
    horizon = 24 if plan_known else 29 - hour
    hours: list[tuple[int, bool]] = []
    for offset in range(hour + 1, min(hour + horizon, 47) + 1):
        is_today = offset < 24
        if offset % 24 in (today_hours if is_today else tomorrow_hours):
            break
        hours.append((offset % 24, is_today))
    return hours
