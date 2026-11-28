"""Helpers for reading Home Assistant State objects safely."""

from datetime import datetime, timedelta

from homeassistant.core import State


def read_float_state(state: State | None) -> float | None:
    """The numeric value of a Home Assistant state, or None if it's
    missing, unknown/unavailable, or not a valid number.

    Takes the State object itself rather than an entity_id, so it works
    equally well for a state you already have in hand (from an event, or
    RestoreEntity.async_get_last_state()) and one you look up yourself
    (state = hass.states.get(entity_id)).
    """
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


# Issue #145: units of the sensors a "stands still" check looks at.
_LIVE_UNITS = frozenset({"W", "kW", "MW", "A", "mA"})
_LIVE_DEVICE_CLASSES = frozenset({"power", "current"})


def stands_still(state: State | None, stale_for: timedelta, now: datetime) -> bool:
    """Whether a power or current sensor with a value other than 0 has not
    reported for stale_for (issue #145).

    On Claus's install (2026-11-28) the main panel's meter stopped without
    going unavailable -- its last value just stayed. A real meter's reading
    always moves a little, and last_reported also moves when an
    integration reports the same value again; but 0 W/A can stand still for
    hours (a device switched off) and counters and the SoC often do, so
    only power/current with a value other than 0 counts.
    """
    value = read_float_state(state)
    if value is None or value == 0:
        return False
    if (
        state.attributes.get("device_class") not in _LIVE_DEVICE_CLASSES
        and state.attributes.get("unit_of_measurement") not in _LIVE_UNITS
    ):
        return False
    return now - state.last_reported >= stale_for
