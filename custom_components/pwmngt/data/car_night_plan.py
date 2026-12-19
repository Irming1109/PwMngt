"""When a car should charge tonight (issue #198, step 1): the plan is only
shown -- data/charger_command.py still starts a night charge at midnight.

No Node-RED counterpart: "Beregninger på nat ladning" starts at midnight.

Rules (Claus 2026-12-18 / 2026-12-19):
- "Charge tonight" and the daily charge run in the cheapest hours between
  00 and 06. With both, the larger one counts.
- Km are known: km / km per kWh at the charger (how the km charged are
  counted, data/charger_data.py). "Full" needs the car's percent and
  battery size, plus the charging loss; without them it starts at midnight.
- The night is only split into several periods when that saves more than
  SPLIT_MIN_SAVING_KR against the cheapest single period.
- A car whose phases aren't known is planned on 1 phase, so it reaches its
  target even if it can't use 3.

Not included yet: the house's own load and the battery's charge in the
same hours (step 3), and another end time than 06 (step 2).

From midnight the plan is kept as it was, so it can be held against what
the charger did; only a new or cancelled order changes it.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import CHARGER_TYPE_OTHER
from ..devices import charger_device_info
from ..properties import hub_properties
from ..properties.car_properties import DEFAULT_KM_PER_KWH, Car
from .battery_charge_decision import auto_detect_tomorrow_prices_entity_id
from .car_data import CHARGE_EFFICIENCY, CarState
from .charger_command import (
    FUSE_FACTOR,
    MODE_DAILY,
    MODE_TONIGHT,
    NIGHT_END_HOUR,
    VOLTAGE,
    ChargerCommandController,
    ChargerControl,
    ChargerInputs,
    calc_phases,
    can_switch_phases,
    daily_missing,
    daily_tonight,
    has_tonight_order,
    in_night,
    night_of,
)
from .charger_data import STATE_NO_CAR, STATE_NO_DEMAND, STATE_UNKNOWN as CHARGER_STATE_UNKNOWN

LOGGER = logging.getLogger(__name__)

PLAN_NONE = "none"
PLAN_WAITING = "waiting_for_prices"
PLAN_CHEAPEST = "cheapest_hours"
PLAN_MIDNIGHT = "from_midnight"

REASON_NO_CAR = "no_car"
REASON_NO_ORDER = "no_order"
REASON_OPERATOR = "operator_control"
REASON_NOT_CONTROLLED = "not_controlled"
REASON_CAR_FULL = "car_full"
REASON_GUEST = "guest_car"
REASON_NOT_READABLE = "car_not_readable"
REASON_NO_CAR_DATA = "no_car_data"
REASON_NO_PRICES = "no_prices"

SPLIT_MIN_SAVING_KR = 2.0
# Below this (kWh) nothing is left to charge.
_MIN_KWH = 0.05


# ---------------------------------------------------------------------------
# Pure calculations.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HourCharge:
    """The charge in one clock hour: from/to are minutes into the hour."""

    hour: int
    from_min: float
    to_min: float
    kwh: float
    price: float

    @property
    def cost(self) -> float:
        return self.kwh * self.price


@dataclass
class NightPlan:
    """One charger's plan for a night -- JSON-safe, kept over a restart."""

    state: str = PLAN_NONE
    reason: str | None = None
    night: str | None = None  # the date the night ends
    mode: str | None = None
    km: int | None = None
    full: bool = False
    kwh: float | None = None
    current_a: int | None = None
    phases: int | None = None
    phases_known: bool | None = None
    periods: list[dict] = field(default_factory=list)
    hours: list[dict] = field(default_factory=list)
    split: bool = False
    # What doesn't fit before 06 -- the charge then goes on until it is done.
    missing_kwh: float = 0.0


def _whole(hour: int, start_min: float, power_kw: float, price: float) -> HourCharge:
    return HourCharge(hour, start_min, 60.0, power_kw * (60.0 - start_min) / 60, price)


def _cut(charge: HourCharge, kwh: float, power_kw: float, at_end: bool) -> HourCharge:
    """Only `kwh` of an hour, in its first or last minutes."""
    minutes = kwh / power_kw * 60
    if at_end:
        return HourCharge(charge.hour, 60.0 - minutes, 60.0, kwh, charge.price)
    return HourCharge(charge.hour, charge.from_min, charge.from_min + minutes, kwh, charge.price)


def _adjoining(first: HourCharge, second: HourCharge) -> bool:
    return second.hour == first.hour + 1 and first.to_min >= 59.99 and second.from_min <= 0.01


def is_split(charges: list[HourCharge]) -> bool:
    return any(not _adjoining(a, b) for a, b in zip(charges, charges[1:]))


def cheapest_hours(available: list[HourCharge], kwh: float, power_kw: float) -> list[HourCharge]:
    """The cheapest hours wherever they are; the dearest one only for what
    is left -- next to a neighbouring chosen hour when it can be."""
    chosen: dict[int, HourCharge] = {}
    left = kwh
    for charge in sorted(available, key=lambda c: (c.price, c.hour)):
        if left <= _MIN_KWH:
            break
        if charge.kwh > left:
            # The last and dearest: every chosen hour is already in place.
            at_end = charge.hour + 1 in chosen and charge.hour - 1 not in chosen
            charge = _cut(charge, left, power_kw, at_end)
        chosen[charge.hour] = charge
        left -= charge.kwh
    return [chosen[hour] for hour in sorted(chosen)]


def cheapest_period(available: list[HourCharge], kwh: float, power_kw: float) -> list[HourCharge]:
    """The cheapest single period -- it starts or ends on the hour, so the
    part of an hour can be in either end."""
    best: list[HourCharge] = []
    for hours in (available, available[::-1]):
        for first in range(len(hours)):
            period: list[HourCharge] = []
            left = kwh
            for charge in hours[first:]:
                if charge.kwh > left:
                    charge = _cut(charge, left, power_kw, at_end=hours is not available)
                period.append(charge)
                left -= charge.kwh
                if left <= _MIN_KWH:
                    break
            period.sort(key=lambda c: c.hour)
            if left > _MIN_KWH or is_split(period):
                continue
            if not best or sum(c.cost for c in period) < sum(c.cost for c in best) - 0.005:
                best = period
    return best


def choose_hours(
    prices: dict[int, float], kwh: float, power_kw: float, start: datetime
) -> tuple[list[HourCharge], float]:
    """The hours to charge in, from `start` (midnight, or now when the
    night has begun), and the kWh that don't fit before 06."""
    available = [
        _whole(hour, start.minute if hour == start.hour else 0.0, power_kw, prices[hour])
        for hour in range(start.hour, NIGHT_END_HOUR)
        if hour in prices
    ]
    room = sum(charge.kwh for charge in available)
    if kwh >= room - _MIN_KWH:
        return available, max(0.0, kwh - room)
    split = cheapest_hours(available, kwh, power_kw)
    if not is_split(split):
        return split, 0.0
    single = cheapest_period(available, kwh, power_kw)
    if single and sum(c.cost for c in single) - sum(c.cost for c in split) <= SPLIT_MIN_SAVING_KR:
        return single, 0.0
    return split, 0.0


def night_order(
    charger: ChargerInputs, control: ChargerControl, now: datetime
) -> tuple[str, int | None, bool] | None:
    """What the coming (or running) night should charge: (mode, km, full).
    The larger of "Charge tonight" and the daily charge."""
    night = night_of(now)
    tonight = None
    if has_tonight_order(control) and control.tonight_night == night:
        tonight = (MODE_TONIGHT, control.tonight_km, control.tonight_full)
        if control.tonight_full:
            return tonight
    if (
        control.daily_done_night != night
        and not charger.skip_tonight
        and daily_tonight(now, charger.every_day)
    ):
        km, full = daily_missing(charger)
        if full or (km is not None and (tonight is None or km > (tonight[1] or 0))):
            return MODE_DAILY, km, full
    return tonight


def plan_phases(charger: ChargerInputs, control: ChargerControl) -> tuple[int, bool]:
    """The phases to plan with, and whether they are known. An order
    switches an Easee up to 3 phases, so what it charges on now (1 phase
    on the sun) says nothing."""
    if can_switch_phases(charger):
        known = control.car_phases or charger.car_phases_known
        if known is None and charger.session_phases == 3:
            known = 3
    else:
        known = charger.session_phases or charger.car_phases_known
        if known is None:
            return calc_phases(charger, control), False
    return (known, True) if known else (1, False)


def needed_kwh(
    car: Car | None, car_state: CarState, km: int | None, full: bool
) -> tuple[float | None, str | None]:
    """The kWh from the charger -- or why they aren't known."""
    if not full:
        return (km or 0) / (car.km_per_kwh if car else DEFAULT_KM_PER_KWH), None
    if car is None:
        return None, REASON_GUEST
    if not car.intelligent or not car.battery_kwh:
        return None, REASON_NOT_READABLE
    if not car_state.known or car_state.soc is None:
        return None, REASON_NO_CAR_DATA
    missing = max(0.0, car.charge_limit - car_state.soc) / 100 * car.battery_kwh
    return missing / CHARGE_EFFICIENCY, None


def plan_night(
    charger: ChargerInputs,
    control: ChargerControl,
    car: Car | None,
    car_state: CarState,
    prices: dict[int, float],
    fuse_a: float | None,
    now: datetime,
) -> NightPlan:
    """The plan for the coming night, or the rest of the running one."""
    night = night_of(now)
    plan = NightPlan(night=night.isoformat())

    def none(reason: str) -> NightPlan:
        plan.reason = reason
        return plan

    if not charger.installed or charger.charger_type == CHARGER_TYPE_OTHER:
        return none(REASON_NOT_CONTROLLED)
    if control.operator or charger.operator_controlled:
        return none(REASON_OPERATOR)
    if charger.state in (None, STATE_NO_CAR, CHARGER_STATE_UNKNOWN):
        return none(REASON_NO_CAR)
    order = night_order(charger, control, now)
    if order is None:
        return none(REASON_NO_ORDER)
    plan.mode, plan.km, plan.full = order
    if charger.state == STATE_NO_DEMAND:
        return none(REASON_CAR_FULL)
    kwh, unknown = needed_kwh(car, car_state, plan.km, plan.full)
    if kwh is not None and kwh <= _MIN_KWH:
        return none(REASON_CAR_FULL)

    current_a = charger.manual_max_a
    if fuse_a is not None:
        current_a = min(current_a, int(fuse_a * FUSE_FACTOR))
    plan.current_a = current_a
    plan.phases, plan.phases_known = plan_phases(charger, control)
    plan.kwh = round(kwh, 1) if kwh is not None else None
    midnight = datetime.combine(night, datetime.min.time(), tzinfo=now.tzinfo)
    start = now.replace(second=0, microsecond=0) if in_night(now) else midnight
    if unknown is not None:
        plan.state, plan.reason = PLAN_MIDNIGHT, unknown
        plan.periods = [{"start": start.isoformat(), "end": None}]
        return plan
    if not any(hour in prices for hour in range(start.hour, NIGHT_END_HOUR)):
        if in_night(now):
            plan.state, plan.reason = PLAN_MIDNIGHT, REASON_NO_PRICES
            plan.periods = [{"start": start.isoformat(), "end": None}]
        else:
            plan.state = PLAN_WAITING
        return plan

    power_kw = current_a * plan.phases * VOLTAGE / 1000
    charges, missing = choose_hours(prices, kwh, power_kw, start)
    plan.state = PLAN_CHEAPEST
    plan.missing_kwh = round(missing, 1)
    plan.split = is_split(charges)
    plan.hours = [
        {"hour": c.hour, "kwh": round(c.kwh, 1), "price": round(c.price, 2)} for c in charges
    ]
    plan.periods = _periods(charges, midnight)
    return plan


def _periods(charges: list[HourCharge], midnight: datetime) -> list[dict]:
    """The hours joined into periods, as times to the minute."""
    spans: list[list[HourCharge]] = []
    for charge in charges:
        if spans and _adjoining(spans[-1][-1], charge):
            spans[-1].append(charge)
        else:
            spans.append([charge])

    def at(hour: int, minute: float) -> str:
        return (midnight + timedelta(hours=hour, minutes=round(minute))).isoformat()

    return [
        {"start": at(span[0].hour, span[0].from_min), "end": at(span[-1].hour, span[-1].to_min)}
        for span in spans
    ]


def order_signature(charger: ChargerInputs, control: ChargerControl, car: Car | None) -> list:
    """What the user has asked for -- a change replans a running night.
    JSON-safe; without the km left, which fall while the car charges."""
    return [
        control.tonight_km,
        control.tonight_full,
        charger.daily_km,
        charger.daily_full,
        charger.every_day,
        charger.skip_tonight,
        car.car_id if car else None,
    ]


def keep_plan(
    plan: NightPlan,
    signature: list | None,
    new_signature: list,
    charger: ChargerInputs,
    control: ChargerControl,
    now: datetime,
) -> bool:
    """Whether the running night's plan stays as it is."""
    if not in_night(now) or plan.night != now.date().isoformat():
        return False
    if plan.state not in (PLAN_CHEAPEST, PLAN_MIDNIGHT) or charger.state == STATE_NO_CAR:
        return False
    if control.operator:
        return False
    if signature == new_signature or charger.state in (None, CHARGER_STATE_UNKNOWN):
        return True
    # The finished order is removed -- the plan it followed isn't.
    return control.daily_done_night == now.date() and night_order(charger, control, now) is None


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


def night_prices(hass: HomeAssistant, entry: ConfigEntry, night: date, now: datetime) -> dict[int, float]:
    """The purchase price per hour on the date the night ends -- never
    Strømligning's forecast."""
    if night == now.date():
        return hub_properties.electricity_prices_today(hass, entry, night.isoformat())
    return hub_properties.electricity_prices_tomorrow(
        hass, entry, auto_detect_tomorrow_prices_entity_id(hass)
    )


class _StoredPlan(ExtraStoredData):
    def __init__(self, data: dict) -> None:
        self._data = data

    def as_dict(self) -> dict:
        return self._data


class PwMngtCarNightPlanSensor(RestoreEntity, SensorEntity):
    """Issue #198: the night plan per charger -- shown, not used."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "car_night_plan"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = [PLAN_NONE, PLAN_WAITING, PLAN_CHEAPEST, PLAN_MIDNIGHT]
    _attr_icon = "mdi:clock-star-four-points-outline"

    def __init__(self, entry: ConfigEntry, charger: dict, controller: ChargerCommandController) -> None:
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_car_night_plan"
        self._attr_device_info = charger_device_info(entry, charger)
        self._entry = entry
        self._charger_id = charger["id"]
        self._controller = controller
        self._plan: NightPlan | None = None
        self._signature: list | None = None
        self._failed = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_data = await self.async_get_last_extra_data()
        if last_data is not None:
            self._restore(last_data.as_dict())
        self.async_on_remove(self._controller.async_add_run_listener(self._handle_run))

    def _restore(self, data: dict) -> None:
        try:
            self._plan = NightPlan(**data["plan"])
            self._signature = data["signature"]
        except (KeyError, TypeError):
            self._plan = None

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return _StoredPlan(
            {"plan": asdict(self._plan) if self._plan else None, "signature": self._signature}
        )

    @callback
    def _handle_run(self, chargers: dict[str, ChargerInputs], fuse_a: float | None, now: datetime) -> None:
        """After each run of the charger command. An error here must never
        reach the charging, and is logged once."""
        try:
            self._update(chargers[self._charger_id], fuse_a, now)
            self._failed = False
        except Exception:  # noqa: BLE001
            if not self._failed:
                LOGGER.exception("Night plan for %s failed", self._charger_id)
            self._failed = True

    def _update(self, charger: ChargerInputs, fuse_a: float | None, now: datetime) -> None:
        control = self._controller.controls[self._charger_id]
        cars = self._controller.cars
        car = cars.current_car(self._entry, self._charger_id)
        signature = order_signature(charger, control, car)
        if self._plan is not None and keep_plan(
            self._plan, self._signature, signature, charger, control, now
        ):
            plan = self._plan
        else:
            prices = night_prices(self.hass, self._entry, night_of(now), now)
            car_state = cars.states.get(self._charger_id) or CarState()
            plan = plan_night(charger, control, car, car_state, prices, fuse_a, now)
        if charger.state not in (None, CHARGER_STATE_UNKNOWN):
            self._signature = signature
        if plan == self._plan and self._attr_native_value is not None:
            return
        self._plan = plan
        self._attr_native_value = plan.state
        self._attr_extra_state_attributes = {
            key: value for key, value in asdict(plan).items() if key != "state"
        }
        self.async_write_ha_state()

    _attr_native_value: str | None = None
