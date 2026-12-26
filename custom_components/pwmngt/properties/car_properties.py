"""The cars created in PwMngt (issue #206).

Each car is a config subentry ("Add car" on PwMngt's page under Devices &
services) -- its data is the one place a car's settings live. The selects
on the car's device and each charger's "Standard car" show them and write
a change back here, so a car that is deleted takes everything with it.

A car's data also holds what PwMngt has measured about it
(CAR_PHASES, CAR_ONE_PERIOD, CAR_RANGE_KM_PER_KWH) -- and, with an efficiency sensor chosen (issue #211), its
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
    CAR_ONE_PERIOD,
    CAR_PHASES,
    CAR_PERIOD_WEEKDAYS,
    CAR_DAILY_NONE,
    CAR_RANGE_ENTITY,
    CAR_RANGE_KM_PER_KWH,
    CAR_SKIP_NIGHT,
    CAR_TONIGHT_ORDER,
    CAR_DAILY_DONE_NIGHT,
    CAR_REFRESH_ENTITY,
    CAR_SOC_ENTITY,
    CAR_STANDARD_CHARGERS,
    CAR_STATE_UNIT,
    CAR_UNIT_PERCENT,
    SUBENTRY_TYPE_CAR,
)

# What a guest car -- and a car without the field -- is taken to drive on
# a kWh: the old charger setting's default.
DEFAULT_KM_PER_KWH = 5.0
DEFAULT_CHARGE_LIMIT = 100.0
# "Charge tonight" is done by this hour unless another is chosen -- for that
# order only, so a late hour isn't reused before a workday (Claus 2026-12-26).
DEFAULT_READY_BY = 6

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
    state_unit: str = CAR_UNIT_PERCENT
    one_period: bool = False
    range_km_per_kwh: float | None = None
    # Issue #217. Not compared: Car is used to see whether the car changed.
    tonight_order: dict | None = field(default=None, compare=False)
    skip_night: str | None = None
    daily_done_night: str | None = None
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
        state_unit=data.get(CAR_STATE_UNIT) or CAR_UNIT_PERCENT,
        one_period=bool(data.get(CAR_ONE_PERIOD)),
        range_km_per_kwh=data.get(CAR_RANGE_KM_PER_KWH),
        tonight_order=data.get(CAR_TONIGHT_ORDER) or None,
        skip_night=data.get(CAR_SKIP_NIGHT),
        daily_done_night=data.get(CAR_DAILY_DONE_NIGHT),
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


def standard_cars(entry: ConfigEntry) -> dict[str, str]:
    """Each charger's standard car id, from the cars' data."""
    found: dict[str, str] = {}
    for car in cars(entry):
        for charger_id in car.standard_chargers:
            found.setdefault(charger_id, car.car_id)
    return found


def reassign_standard(
    current: dict[str, str], charger_id: str, car_id: str | None, car_ids: list[str]
) -> dict[str, str]:
    """A car is the standard car of one charger only (Claus 2026-12-20):
    made the standard car here, it leaves the other charger, which gets
    this charger's former standard car -- else a car that is no charger's
    standard car, else none."""
    new = {cid: car for cid, car in current.items() if cid != charger_id}
    if car_id is not None:
        new[charger_id] = car_id
    previous = current.get(charger_id)
    for other in [cid for cid, car in new.items() if cid != charger_id and car == car_id]:
        del new[other]
        used = set(new.values())
        if previous is not None and previous != car_id and previous not in used:
            new[other] = previous
        elif free := next((car for car in car_ids if car not in used and car != car_id), None):
            new[other] = free
    return new


def single_standard(cars_chargers: list[tuple[str, tuple[str, ...]]]) -> dict[str, str]:
    """Before Claus's rule a car could be the standard car of several
    chargers: it keeps the first, the others get a car that is no
    charger's standard car, else none."""
    new: dict[str, str] = {}
    surplus: list[str] = []
    for car_id, chargers in cars_chargers:
        for index, charger_id in enumerate(sorted(chargers)):
            if charger_id in new:
                continue
            if index == 0:
                new[charger_id] = car_id
            else:
                surplus.append(charger_id)
    for charger_id in surplus:
        if charger_id in new:
            continue
        used = set(new.values())
        if free := next((car for car, _ in cars_chargers if car not in used), None):
            new[charger_id] = free
    return new


@callback
def async_apply_standard(
    hass: HomeAssistant, entry: ConfigEntry, mapping: dict[str, str], skip_car_id: str | None = None
) -> None:
    """Write charger -> standard car back to the cars (skip_car_id: the car
    a dialog is about to save itself)."""
    for car in cars(entry):
        if car.car_id == skip_car_id:
            continue
        chargers = sorted(cid for cid, car_id in mapping.items() if car_id == car.car_id)
        if chargers != sorted(car.standard_chargers):
            async_update_car(hass, entry, car.car_id, {CAR_STANDARD_CHARGERS: chargers})


@callback
def async_single_standard(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """At startup: no car is the standard car of more than one charger."""
    found = [(car.car_id, car.standard_chargers) for car in cars(entry)]
    if any(len(chargers) > 1 for _, chargers in found):
        async_apply_standard(hass, entry, single_standard(found))


@callback
def async_set_standard_car(
    hass: HomeAssistant, entry: ConfigEntry, charger_id: str, car_id: str | None
) -> None:
    """Make a car a charger's standard car (None: a guest car)."""
    car_ids = [car.car_id for car in cars(entry)]
    if car_id is not None and car_id not in car_ids:
        return
    async_apply_standard(hass, entry, reassign_standard(standard_cars(entry), charger_id, car_id, car_ids))
