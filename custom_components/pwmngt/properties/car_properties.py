"""The cars created in PwMngt (issue #206).

Each car is a config subentry ("Add car" on PwMngt's page under Devices &
services) -- its data is the one place a car's settings live. The selects
on the car's device and each charger's "Standard car" show them and write
a change back here, so a car that is deleted takes everything with it.

A car's data also holds what PwMngt has measured about it
(CAR_PHASES) -- and, with an efficiency sensor chosen (issue #211), its
km per kWh as the sensor last gave it. A charger without a car -- none created, or "Guest car" --
is a guest: it charges on sun and when ordered, but has no daily charge.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback

from ..const import (
    CAR_BATTERY_KWH,
    CAR_CHARGE_LIMIT,
    CAR_CHARGE_PERIOD,
    CAR_DAILY_LIMIT,
    CAR_DATA_UPDATED_ENTITY,
    CAR_EFFICIENCY_ENTITY,
    CAR_GUEST,
    CAR_KM_PER_KWH,
    CAR_PHASES,
    CAR_PERIOD_WEEKDAYS,
    CAR_DAILY_NONE,
    CAR_RANGE_ENTITY,
    CAR_REFRESH_ENTITY,
    CAR_SOC_ENTITY,
    CAR_STANDARD_CHARGERS,
    SUBENTRY_TYPE_CAR,
)

# What a guest car -- and a car without the field -- is taken to drive on
# a kWh: the old charger setting's default.
DEFAULT_KM_PER_KWH = 5.0
DEFAULT_CHARGE_LIMIT = 100.0

# Issue #211: a car's efficiency is used between these (the dialog's own
# limits for km/kWh) ...
KM_PER_KWH_MIN = 2.0
KM_PER_KWH_MAX = 12.0
# ... and its sensor may report it in these units -- to km/kWh.
_MILE_KM = 1.609344
EFFICIENCY_UNITS = {
    "km/kWh": lambda value: value,
    "kWh/100km": lambda value: 100 / value,
    "kWh/100 km": lambda value: 100 / value,
    "Wh/km": lambda value: 1000 / value,
    "mi/kWh": lambda value: value * _MILE_KM,
}


def km_per_kwh_from(value: float | None, unit: str | None) -> float | None:
    """A car efficiency sensor's value in km/kWh -- None when it can't be
    read, has an unknown unit or is outside KM_PER_KWH_MIN/MAX."""
    convert = EFFICIENCY_UNITS.get(unit or "")
    if value is None or convert is None or value <= 0:
        return None
    km_per_kwh = round(convert(value), 1)
    return km_per_kwh if KM_PER_KWH_MIN <= km_per_kwh <= KM_PER_KWH_MAX else None


@dataclass(frozen=True)
class Car:
    """One car's settings."""

    car_id: str
    name: str
    battery_kwh: float | None = None
    charge_limit: float = DEFAULT_CHARGE_LIMIT
    km_per_kwh: float = DEFAULT_KM_PER_KWH
    daily_limit: str = CAR_DAILY_NONE
    charge_period: str = CAR_PERIOD_WEEKDAYS
    phases: int | None = None
    soc_entity: str | None = None
    range_entity: str | None = None
    data_updated_entity: str | None = None
    refresh_entity: str | None = None
    efficiency_entity: str | None = None
    standard_chargers: tuple[str, ...] = field(default_factory=tuple)

    @property
    def intelligent(self) -> bool:
        """Whether PwMngt can read the car's own state."""
        return bool(self.soc_entity or self.range_entity)


def car_from_subentry(subentry: ConfigSubentry) -> Car:
    data = subentry.data
    return Car(
        car_id=subentry.subentry_id,
        name=subentry.title,
        battery_kwh=data.get(CAR_BATTERY_KWH),
        charge_limit=data.get(CAR_CHARGE_LIMIT) or DEFAULT_CHARGE_LIMIT,
        km_per_kwh=data.get(CAR_KM_PER_KWH) or DEFAULT_KM_PER_KWH,
        daily_limit=data.get(CAR_DAILY_LIMIT) or CAR_DAILY_NONE,
        charge_period=data.get(CAR_CHARGE_PERIOD) or CAR_PERIOD_WEEKDAYS,
        phases=data.get(CAR_PHASES),
        soc_entity=data.get(CAR_SOC_ENTITY) or None,
        range_entity=data.get(CAR_RANGE_ENTITY) or None,
        data_updated_entity=data.get(CAR_DATA_UPDATED_ENTITY) or None,
        refresh_entity=data.get(CAR_REFRESH_ENTITY) or None,
        efficiency_entity=data.get(CAR_EFFICIENCY_ENTITY) or None,
        standard_chargers=tuple(data.get(CAR_STANDARD_CHARGERS) or ()),
    )


def cars(entry: ConfigEntry) -> list[Car]:
    """Every car created, by name."""
    found = [
        car_from_subentry(subentry)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_TYPE_CAR
    ]
    return sorted(found, key=lambda car: car.name.casefold())


def car_by_id(entry: ConfigEntry, car_id: str | None) -> Car | None:
    subentry = entry.subentries.get(car_id) if car_id else None
    if subentry is None or subentry.subentry_type != SUBENTRY_TYPE_CAR:
        return None
    return car_from_subentry(subentry)


def car_name_error(entry: ConfigEntry, name: str, car_id: str | None) -> str | None:
    """Why a car (None: a new one) can't have this name -- the dialog's error
    key -- or None. The "Car" select tells the cars apart by name."""
    if not name or name.casefold() == CAR_GUEST:
        return "car_name_invalid"
    if any(car.name.casefold() == name.casefold() for car in cars(entry) if car.car_id != car_id):
        return "car_name_taken"
    return None


def standard_car(entry: ConfigEntry, charger_id: str) -> Car | None:
    """The car PwMngt takes to be the one plugged in to a charger -- None:
    a guest car."""
    return next((car for car in cars(entry) if charger_id in car.standard_chargers), None)


def structure(entry: ConfigEntry) -> tuple:
    """What decides which devices and entities the cars have -- a change
    needs a reload, any other setting is read live."""
    return tuple(
        (car.car_id, car.name, car.intelligent, car.efficiency_entity) for car in cars(entry)
    )


@callback
def async_update_car(hass: HomeAssistant, entry: ConfigEntry, car_id: str, updates: dict) -> None:
    """Write changed settings back to the car."""
    subentry = entry.subentries.get(car_id)
    if subentry is None or all(subentry.data.get(key) == value for key, value in updates.items()):
        return
    hass.config_entries.async_update_subentry(entry, subentry, data={**subentry.data, **updates})


@callback
def async_release_chargers(
    hass: HomeAssistant, entry: ConfigEntry, charger_ids: list[str], keep_car_id: str | None
) -> None:
    """A charger has one standard car: take charger_ids from every other
    car than keep_car_id."""
    for car in cars(entry):
        if car.car_id == keep_car_id:
            continue
        left = [cid for cid in car.standard_chargers if cid not in charger_ids]
        if len(left) != len(car.standard_chargers):
            async_update_car(hass, entry, car.car_id, {CAR_STANDARD_CHARGERS: left})


@callback
def async_set_standard_car(
    hass: HomeAssistant, entry: ConfigEntry, charger_id: str, car_id: str | None
) -> None:
    """Make a car a charger's standard car (None: a guest car)."""
    async_release_chargers(hass, entry, [charger_id], car_id)
    car = car_by_id(entry, car_id)
    if car is not None and charger_id not in car.standard_chargers:
        async_update_car(
            hass, entry, car.car_id, {CAR_STANDARD_CHARGERS: sorted([*car.standard_chargers, charger_id])}
        )
