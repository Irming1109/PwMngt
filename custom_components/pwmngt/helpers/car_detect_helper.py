"""Find a car's own entities on its device, so the "Add car" dialog can fill
in its fields (issue #215) -- like the options wizard's inverter auto-detect,
but only on the device the user points at.

An integration PwMngt knows (const.CAR_AUTO_DETECT_KEYS) is matched on its
translation_keys. Any other car, and a key the integration doesn't have, is
matched on kind and unit -- and only when exactly one entity fits, so e.g.
the 12 V battery is never taken for the car's battery. Disabled entities
don't count: they have no value.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from ..const import (
    CAR_AUTO_DETECT_KEYS,
    CAR_CHARGE_LIMIT,
    CAR_DATA_UPDATED_ENTITY,
    CAR_EFFICIENCY_ENTITY,
    CAR_KM_PER_KWH,
    CAR_NAME,
    CAR_RANGE_ENTITY,
    CAR_REFRESH_ENTITY,
    CAR_SOC_ENTITY,
    DOMAIN,
)
from ..properties.car_properties import EFFICIENCY_UNITS, cars, km_per_kwh_from
from .state_helper import read_float_state

# The dialog's limits for the charge limit (car_flow.py).
CHARGE_LIMIT_MIN = 50
CHARGE_LIMIT_MAX = 100


def _is_sensor(entry, device_class: str) -> bool:
    return entry.domain == "sensor" and (entry.device_class or entry.original_device_class) == device_class


def _is_battery(entry) -> bool:
    return _is_sensor(entry, "battery") and entry.unit_of_measurement == "%"


def _is_range(entry) -> bool:
    # The odometer is a distance too, but it only grows.
    state_class = (entry.capabilities or {}).get("state_class")
    return (
        _is_sensor(entry, "distance")
        and entry.unit_of_measurement in ("km", "mi")
        and state_class not in ("total", "total_increasing")
    )


def _is_called(entry, word: str) -> bool:
    return word in f"{entry.translation_key or ''} {entry.original_name or ''}".lower()


# What fits a field on a car of an integration PwMngt doesn't know. A button
# must be called "refresh": PwMngt presses it by itself, and a car's other
# buttons open, start and honk.
_GENERIC = {
    CAR_SOC_ENTITY: _is_battery,
    CAR_RANGE_ENTITY: _is_range,
    CAR_DATA_UPDATED_ENTITY: lambda e: _is_sensor(e, "timestamp") and _is_called(e, "updated"),
    CAR_REFRESH_ENTITY: lambda e: e.domain == "button" and _is_called(e, "refresh"),
    CAR_EFFICIENCY_ENTITY: lambda e: e.domain == "sensor" and e.unit_of_measurement in EFFICIENCY_UNITS,
}


def _single(entries: Iterable) -> str | None:
    found = [entry.entity_id for entry in entries]
    return found[0] if len(found) == 1 else None


def _find(entries: list, field: str) -> str | None:
    """The one entity on a device that fits a field."""
    known = _single(
        entry
        for entry in entries
        if entry.translation_key and entry.translation_key == CAR_AUTO_DETECT_KEYS.get(entry.platform, {}).get(field)
    )
    if known or field not in _GENERIC:
        return known
    return _single(entry for entry in entries if _GENERIC[field](entry))


def _entries_by_device(hass: HomeAssistant) -> dict[str, list]:
    """The enabled entities of every device -- without PwMngt's own, whose
    cars look like cars too."""
    found: dict[str, list] = {}
    for entry in er.async_get(hass).entities.values():
        if entry.device_id and entry.disabled_by is None and entry.platform != DOMAIN:
            found.setdefault(entry.device_id, []).append(entry)
    return found


def car_devices(hass: HomeAssistant, entry: ConfigEntry, car_id: str | None) -> dict[str, str]:
    """The devices that look like a car (battery percent and range), as
    {device id: name} -- without those another car in PwMngt already reads."""
    taken = {
        entity_id
        for car in cars(entry)
        if car.car_id != car_id
        for entity_id in (car.soc_entity, car.range_entity)
        if entity_id
    }
    devices = dr.async_get(hass)
    found: dict[str, str] = {}
    for device_id, entries in _entries_by_device(hass).items():
        if any(e.entity_id in taken for e in entries):
            continue
        known = any(e.platform in CAR_AUTO_DETECT_KEYS for e in entries) and _find(entries, CAR_SOC_ENTITY)
        if not known and not (any(map(_is_battery, entries)) and any(map(_is_range, entries))):
            continue
        device = devices.async_get(device_id)
        if device is not None:
            found[device_id] = device.name_by_user or device.name or device_id
    return dict(sorted(found.items(), key=lambda item: item[1].casefold()))


def find_car_fields(hass: HomeAssistant, device_id: str) -> dict[str, Any]:
    """What a car's device can fill in, by the dialog's field names. A field
    without a sure match is left out."""
    entries = _entries_by_device(hass).get(device_id, [])
    fields: dict[str, Any] = {}
    for field in _GENERIC:
        if entity_id := _find(entries, field):
            fields[field] = entity_id

    device = dr.async_get(hass).async_get(device_id)
    if device is not None and (name := device.name_by_user or device.name):
        fields[CAR_NAME] = name

    limit_entity = _find(entries, CAR_CHARGE_LIMIT)
    limit = read_float_state(hass.states.get(limit_entity)) if limit_entity else None
    if limit is not None and CHARGE_LIMIT_MIN <= limit <= CHARGE_LIMIT_MAX:
        fields[CAR_CHARGE_LIMIT] = limit

    if efficiency := fields.get(CAR_EFFICIENCY_ENTITY):
        state = hass.states.get(efficiency)
        unit = state.attributes.get("unit_of_measurement") if state else None
        if (km_per_kwh := km_per_kwh_from(read_float_state(state), unit)) is not None:
            fields[CAR_KM_PER_KWH] = km_per_kwh
    return fields
