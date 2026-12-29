"""When a car should charge tonight (issue #198). "Charge tonight" and the
daily charge follow the plan: data/charger_command.py waits while the plan
says so (ChargerInputs.night_hold).

No Node-RED counterpart: "Beregninger på nat ladning" starts at midnight.

Rules (Claus 2026-12-18 / 2026-12-19):
- "Charge tonight" and the daily charge run in the cheapest hours from
  midnight. An order turns the daily charge off for its night, whichever
  is larger (Claus 2026-12-21).
- Km are known: km / km per kWh at the charger (how the km charged are
  counted, data/charger_data.py). "Full" needs the car's percent and
  battery size, plus the charging loss; without them it starts at midnight.
  The percent is the car's own, or stated by the user (data/car_data.py).
- "Charge tonight" is to be done by the hour chosen (04-10 or 17, 06 for
  each new order); a car that isn't goes on until it is. The daily charge always ends at 06.
- "Full" is ordered "From midnight" (without an end hour) or in the
  "Cheapest hours". A guest car has no battery size and only gets "Full"
  from midnight.
- A car that didn't start by itself after a pause gets one period.
- The night is only split into several periods when that saves more than
  SPLIT_MIN_SAVING_KR against the cheapest single period.
- A car whose phases aren't known is planned on 1 phase, so it reaches its
  target even if it can't use 3.

- A charge that falls BEHIND_KWH behind its plan (the fuse, a car that
  wakes up late) gets the rest of the night planned again. It only stops
  for cheaper hours later when that saves more than SPLIT_MIN_SAVING_KR,
  and never when the plan has no more periods: then it goes on until done.

The house battery's plan counts on what the cars leave of the fuse
(battery_shares(), step 3a). Not included: the house's own load. The car
always gets its cheapest hours -- weighing it against the battery (3b) was
dropped, as the night hours cost nearly the same (Claus 2026-12-28).

Every period has its estimated "cost" (kr, at the purchase price), which
the EV card shows after the times (Claus 2026-12-23).

From midnight the plan is kept; only a new or cancelled order, or falling
behind, changes it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from ..const import CHARGER_TYPE_OTHER
from ..devices import charger_device_info
from ..helpers.state_helper import read_float_state
from ..properties import hub_properties, pv_properties
from ..properties.car_properties import DEFAULT_KM_PER_KWH, Car
from .battery_car_room import CarNight, battery_hour_shares, car_spans
from .battery_charge_decision import auto_detect_tomorrow_prices_entity_id
from .car_data import CHARGE_EFFICIENCY, CarSessions, CarState
from .charger_command import (
    COMMAND_CHARGE,
    FUSE_FACTOR,
    MODE_DAILY,
    MODE_TONIGHT,
    NIGHT_END_HOUR,
    STAGE_RUNNING,
    VOLTAGE,
    WAY_MIDNIGHT,
    ChargerCommandController,
    ChargerControl,
    ChargerInputs,
    SharedInputs,
    calc_phases,
    can_switch_phases,
    daily_missing,
    daily_tonight,
    has_tonight_order,
    planned_night,
)
from .charger_data import STATE_NO_CAR, STATE_NO_DEMAND, STATE_UNKNOWN as CHARGER_STATE_UNKNOWN
from .power_budget import CarWish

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
REASON_CHOSEN = "chosen"

SPLIT_MIN_SAVING_KR = 2.0
# Below this (kWh) nothing is left to charge.
_MIN_KWH = 0.05
# How far (points) below its charge limit a full car's own battery level may be.
_FULL_MARGIN_PCT = 5
# The km are whole numbers and a start takes a few minutes, so a little
# less than planned isn't falling behind.
BEHIND_KWH = 0.5
# A lower power than this isn't used for planning the rest (6 A on 1 phase).
_MIN_POWER_KW = 1.38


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
    # The hour the night ends for this charge.
    end_hour: int = NIGHT_END_HOUR
    # What doesn't fit before then -- the charge then goes on until it is done.
    missing_kwh: float = 0.0
    # How often the rest was planned again because the charge fell behind.
    replanned: int = 0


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
    prices: dict[int, float],
    kwh: float,
    power_kw: float,
    start: datetime,
    end_hour: int = NIGHT_END_HOUR,
    one_period: bool = False,
) -> tuple[list[HourCharge], float]:
    """The hours to charge in, from `start` (midnight, or now when the
    night has begun), and the kWh that don't fit before end_hour."""
    available = [
        _whole(hour, start.minute if hour == start.hour else 0.0, power_kw, prices[hour])
        for hour in range(start.hour, end_hour)
        if hour in prices
    ]
    room = sum(charge.kwh for charge in available)
    if kwh >= room - _MIN_KWH:
        return available, max(0.0, kwh - room)
    split = cheapest_hours(available, kwh, power_kw)
    if not is_split(split):
        return split, 0.0
    single = cheapest_period(available, kwh, power_kw)
    saving = sum(c.cost for c in single) - sum(c.cost for c in split)
    if single and (one_period or saving <= SPLIT_MIN_SAVING_KR):
        return single, 0.0
    return split, 0.0


def night_order(
    charger: ChargerInputs, control: ChargerControl, now: datetime
) -> tuple[str, int | None, bool] | None:
    """What the coming (or running) night should charge: (mode, km, full).
    "Charge tonight" instead of the daily charge, like wanted_order()."""
    night = planned_night(control, now)
    if has_tonight_order(control) and control.tonight_night == night:
        return MODE_TONIGHT, control.tonight_km, control.tonight_full
    if (
        control.daily_done_night != night
        and not charger.skip_tonight
        and daily_tonight(now, charger.every_day)
    ):
        km, full = daily_missing(charger)
        if full or km is not None:
            return MODE_DAILY, km, full
    return None


def is_daily_car_full(control: ChargerControl, car: Car | None, car_state: CarState) -> bool:
    """Issue #235: a car that filled up needs no daily charge until it has
    charged again or been unplugged, though the daily km aren't reached. The
    car's own battery level wins: it may have stopped early, or used power
    since. A stated level is only a guess, so there the car's stop counts."""
    if not control.filled_up:
        return False
    if car is None or not car.intelligent or not car_state.known or car_state.soc is None:
        return True
    return car_state.soc >= car.charge_limit - _FULL_MARGIN_PCT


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
    if not car_state.known or car_state.soc is None or not car.battery_kwh:
        return None, REASON_NO_CAR_DATA if car.intelligent else REASON_NOT_READABLE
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
    night = planned_night(control, now)
    running = night == now.date()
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
    if charger.state == STATE_NO_DEMAND or (plan.mode == MODE_DAILY and charger.daily_car_full):
        return none(REASON_CAR_FULL)
    if plan.mode == MODE_TONIGHT:
        plan.end_hour = control.tonight_end_hour
    kwh, unknown = needed_kwh(car, car_state, plan.km, plan.full)
    if plan.mode == MODE_TONIGHT and plan.full and control.tonight_way == WAY_MIDNIGHT:
        unknown = REASON_CHOSEN
    elif kwh is not None and kwh <= _MIN_KWH:
        return none(REASON_CAR_FULL)

    current_a = charger.manual_max_a
    if fuse_a is not None:
        current_a = min(current_a, int(fuse_a * FUSE_FACTOR))
    plan.current_a = current_a
    plan.phases, plan.phases_known = plan_phases(charger, control)
    plan.kwh = round(kwh, 1) if kwh is not None else None
    midnight = datetime.combine(night, datetime.min.time(), tzinfo=now.tzinfo)
    start = now.replace(second=0, microsecond=0) if running else midnight
    if unknown is not None:
        plan.state, plan.reason = PLAN_MIDNIGHT, unknown
        plan.periods = [{"start": start.isoformat(), "end": None}]
        return plan
    if not any(hour in prices for hour in range(start.hour, plan.end_hour)):
        if running:
            plan.state, plan.reason = PLAN_MIDNIGHT, REASON_NO_PRICES
            plan.periods = [{"start": start.isoformat(), "end": None}]
        else:
            plan.state = PLAN_WAITING
        return plan

    power_kw = current_a * plan.phases * VOLTAGE / 1000
    charges, missing = choose_hours(
        prices, kwh, power_kw, start, plan.end_hour, car is not None and car.one_period
    )
    plan.state = PLAN_CHEAPEST
    plan.missing_kwh = round(missing, 1)
    plan.split = is_split(charges)
    plan.hours = _shown_hours(charges)
    plan.periods = _periods(charges, midnight)
    _add_cost_after_end(plan.periods, prices, missing, power_kw, plan.end_hour)
    return plan


def _shown_hours(charges: list[HourCharge]) -> list[dict]:
    return [{"hour": c.hour, "kwh": round(c.kwh, 1), "price": round(c.price, 2)} for c in charges]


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
        {
            "start": at(span[0].hour, span[0].from_min),
            "end": at(span[-1].hour, span[-1].to_min),
            "cost": round(sum(charge.cost for charge in span), 2),
        }
        for span in spans
    ]


def _add_cost_after_end(
    periods: list[dict], prices: dict[int, float], missing: float, power_kw: float, end_hour: int
) -> None:
    """What doesn't fit before end_hour is charged right after it, so it is
    part of the last period's cost -- which isn't known without the prices."""
    if not periods or missing <= _MIN_KWH:
        return
    hours = int(missing / power_kw) + 1
    if any(hour not in prices for hour in range(end_hour, end_hour + hours)):
        periods[-1]["cost"] = None
        return
    after_end = datetime.min.replace(hour=end_hour)
    after = _from_now_on(prices, missing, power_kw, after_end, end_hour + hours)
    periods[-1]["cost"] = round(periods[-1]["cost"] + sum(charge.cost for charge in after), 2)


def order_signature(
    charger: ChargerInputs, control: ChargerControl, car: Car | None, stated_at: datetime | None = None
) -> list:
    """What the user has asked for -- a change replans a running night.
    JSON-safe; without the km left, which fall while the car charges. The
    daily charge's settings mean nothing while there is an order. What the
    user stated is on the car only matters for "Full"."""
    daily = [charger.daily_km, charger.daily_full, charger.every_day, charger.skip_tonight]
    return [
        control.tonight_km,
        control.tonight_full,
        *([None] * len(daily) if has_tonight_order(control) else daily),
        car.car_id if car else None,
        control.tonight_way,
        control.tonight_end_hour,
        stated_at.isoformat()
        if stated_at and (control.tonight_full if has_tonight_order(control) else charger.daily_full)
        else None,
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
    if planned_night(control, now) != now.date() or plan.night != now.date().isoformat():
        return False
    if plan.state not in (PLAN_CHEAPEST, PLAN_MIDNIGHT) or charger.state == STATE_NO_CAR:
        return False
    if control.operator:
        return False
    if signature == new_signature or charger.state in (None, CHARGER_STATE_UNKNOWN):
        return True
    # The finished order is removed -- the plan it followed isn't.
    return control.daily_done_night == now.date() and night_order(charger, control, now) is None


def is_followed(plan: NightPlan, charger: ChargerInputs, control: ChargerControl) -> bool:
    """Whether the night's charge runs by this plan -- "Charge tonight", or
    the daily charge until it is done."""
    if plan.state != PLAN_CHEAPEST:
        return False
    if plan.mode == MODE_TONIGHT:
        return (
            has_tonight_order(control)
            and control.tonight_km == plan.km
            and control.tonight_full == plan.full
            and control.tonight_night is not None
            and control.tonight_night.isoformat() == plan.night
        )
    return (
        plan.mode == MODE_DAILY
        and not has_tonight_order(control)
        and charger.daily_full == plan.full
        and (plan.full or charger.daily_km is not None)
        and (control.daily_done_night is None or control.daily_done_night.isoformat() != plan.night)
    )


def _spans(plan: NightPlan) -> list[tuple[datetime, datetime]]:
    return [
        (datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"])) for p in plan.periods
    ]


def _minutes_left(plan: NightPlan, now: datetime) -> float:
    return sum(max(0.0, (end - max(start, now)).total_seconds() / 60) for start, end in _spans(plan))


def _is_running(plan: NightPlan, now: datetime) -> bool:
    """Whether it is the plan's night, before its end hour."""
    return plan.night == now.date().isoformat() and now.hour < plan.end_hour


def _runs_plan(plan: NightPlan, control: ChargerControl) -> bool:
    return control.command == COMMAND_CHARGE and control.mode == plan.mode


def night_hold(plan: NightPlan, charger: ChargerInputs, control: ChargerControl, now: datetime) -> bool:
    """Whether the night's charge waits for its next period. Never without
    a later one: what is left then charges until it is done."""
    if not _is_running(plan, now) or not is_followed(plan, charger, control):
        return False
    spans = _spans(plan)
    if any(start <= now < end for start, end in spans):
        return False
    return any(start > now for start, _ in spans)


def remaining_kwh(
    plan: NightPlan, charger: ChargerInputs, control: ChargerControl, car: Car | None, car_state: CarState
) -> float | None:
    """What the night's charge still needs -- None when not known now."""
    if plan.full:
        return needed_kwh(car, car_state, None, True)[0]
    km_per_kwh = car.km_per_kwh if car else DEFAULT_KM_PER_KWH
    if charger.km_charged is None:
        return None
    if plan.mode == MODE_DAILY:
        km, _ = daily_missing(charger)
        return (km or 0) / km_per_kwh
    begun = MODE_TONIGHT in (control.mode, control.fuse_paused_mode, control.offline_mode)
    if begun and control.target_km is not None:
        km = control.target_km - charger.km_charged
    else:
        km = control.tonight_km or 0
    return max(0.0, km / km_per_kwh)


def _plan_power_kw(plan: NightPlan) -> float:
    return (plan.current_a or 0) * (plan.phases or 1) * VOLTAGE / 1000


def is_behind(
    plan: NightPlan,
    charger: ChargerInputs,
    control: ChargerControl,
    car: Car | None,
    car_state: CarState,
    now: datetime,
) -> bool:
    """The rest of the plan is too little for what is left -- unless it
    already takes the whole rest of the night."""
    left = remaining_kwh(plan, charger, control, car, car_state)
    if left is None:
        return False
    minutes = _minutes_left(plan, now)
    end = datetime.combine(now.date(), datetime.min.time(), tzinfo=now.tzinfo) + timedelta(hours=plan.end_hour)
    if minutes >= (end - now).total_seconds() / 60 - 1:
        return False
    return left > minutes / 60 * _plan_power_kw(plan) + BEHIND_KWH


def replan_rest(
    plan: NightPlan,
    charger: ChargerInputs,
    control: ChargerControl,
    car: Car | None,
    car_state: CarState,
    prices: dict[int, float],
    now: datetime,
) -> NightPlan:
    """The rest of the night planned again, from now, at the power the car
    really gets once it is past its start."""
    kwh = remaining_kwh(plan, charger, control, car, car_state) or 0.0
    power_kw = _plan_power_kw(plan)
    running = _runs_plan(plan, control)
    if running and control.stage == STAGE_RUNNING and charger.power_w:
        power_kw = max(_MIN_POWER_KW, min(power_kw, charger.power_w / 1000))
    start = now.replace(second=0, microsecond=0)
    if any(hour not in prices for hour in range(start.hour, plan.end_hour)):
        # Without every price the rest can't be compared: charge now.
        return replace(
            plan,
            state=PLAN_MIDNIGHT,
            reason=REASON_NO_PRICES,
            periods=[{"start": start.isoformat(), "end": None}],
            replanned=plan.replanned + 1,
        )
    one_period = car is not None and car.one_period
    charges, missing = choose_hours(prices, kwh, power_kw, start, plan.end_hour, one_period)
    if running:
        # A running charge only stops when it pays -- and never for a car
        # that doesn't wake after a pause.
        onwards = _from_now_on(prices, kwh, power_kw, start, plan.end_hour)
        if one_period or sum(c.cost for c in onwards) - sum(c.cost for c in charges) <= SPLIT_MIN_SAVING_KR:
            charges = onwards
    midnight = datetime.combine(now.date(), datetime.min.time(), tzinfo=now.tzinfo)
    past = [
        {"start": begin.isoformat(), "end": min(end, start).isoformat()}
        for begin, end in _spans(plan)
        if begin < start
    ]
    rest = _periods(charges, midnight)
    _add_cost_after_end(rest, prices, missing, power_kw, plan.end_hour)
    if past and rest and past[-1]["end"] == rest[0]["start"]:
        rest[0]["start"] = past.pop()["start"]
    return replace(
        plan,
        periods=past + rest,
        hours=_shown_hours(charges),
        split=len(past) + len(rest) > 1,
        missing_kwh=round(missing, 1),
        replanned=plan.replanned + 1,
    )


def _from_now_on(
    prices: dict[int, float], kwh: float, power_kw: float, start: datetime, end_hour: int
) -> list[HourCharge]:
    """The charge without a stop, as far as the night goes."""
    charges: list[HourCharge] = []
    for hour in range(start.hour, end_hour):
        if kwh <= _MIN_KWH:
            break
        charge = _whole(hour, start.minute if hour == start.hour else 0.0, power_kw, prices[hour])
        if charge.kwh > kwh:
            charge = _cut(charge, kwh, power_kw, at_end=False)
        charges.append(charge)
        kwh -= charge.kwh
    return charges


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


def battery_shares(
    hass: HomeAssistant,
    entry: ConfigEntry,
    plans: dict[str, NightPlan],
    chargers: dict[str, ChargerInputs],
    cars: CarSessions,
    house_phase: Callable[[str], int | None],
    shared: SharedInputs,
) -> dict[str, dict[int, float]]:
    """Night (the date it ends) -> hour -> how much of a normal charge hour
    the planned cars leave the house battery (data/battery_car_room.py)."""
    if not shared.charger_control or not shared.fuse_a:
        return {}
    nights: dict[str, list[CarNight]] = {}
    # The budget gives the prioritized charger its current first.
    for charger_id in sorted(plans, key=lambda cid: cid != shared.priority):
        plan = plans[charger_id]
        if not plan.night or not plan.periods or not plan.current_a or charger_id not in chargers:
            continue
        midnight = datetime.combine(
            date.fromisoformat(plan.night), datetime.min.time(), tzinfo=shared.now.tzinfo
        )
        phases = plan.phases or 1
        car = cars.current_car(entry, charger_id)
        spans = car_spans(
            plan.periods,
            midnight,
            plan.current_a * phases * VOLTAGE / 1000,
            plan.kwh,
            car.battery_kwh / CHARGE_EFFICIENCY if car is not None and car.battery_kwh else None,
            plan.missing_kwh,
            NIGHT_END_HOUR,
        )
        wish = CarWish(
            charger_id=charger_id,
            want_a=plan.current_a,
            current_a=0.0,
            phases=phases,
            house_phase=house_phase(charger_id) if phases == 1 else None,
        )
        nights.setdefault(plan.night, []).append(CarNight(wish, spans))
    if not nights:
        return {}
    max_charge_id = pv_properties.battery_max_charge_effect_entity_id(hass, entry)
    max_charge_w = read_float_state(hass.states.get(max_charge_id)) if max_charge_id else None
    house_kwh = pv_properties.night_hour_consumption(hass, entry)
    return {
        night: battery_hour_shares(
            datetime.combine(date.fromisoformat(night), datetime.min.time(), tzinfo=shared.now.tzinfo),
            night_cars,
            shared.fuse_a,
            max_charge_w or 0.0,
            house_kwh,
        )
        for night, night_cars in nights.items()
    }


class NightPlanner:
    """Issue #198: each charger's night plan, worked out just before every
    run of the charger command and handed to it as ChargerInputs.night_hold.
    Kept over a restart with the command's own data."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self.plans: dict[str, NightPlan] = {}
        self._signatures: dict[str, list] = {}
        self._failed: set[str] = set()
        self._followed: set[str] = set()

    def restore(self, charger_id: str, data: object) -> None:
        if not isinstance(data, dict):
            return
        try:
            self.plans[charger_id] = NightPlan(**data["plan"])
            self._signatures[charger_id] = data["signature"]
        except (KeyError, TypeError):
            self.plans.pop(charger_id, None)

    def stored(self, charger_id: str) -> dict | None:
        plan = self.plans.get(charger_id)
        return {"plan": asdict(plan), "signature": self._signatures.get(charger_id)} if plan else None

    def update(
        self,
        charger_id: str,
        charger: ChargerInputs,
        control: ChargerControl,
        cars: CarSessions,
        fuse_a: float | None,
        now: datetime,
    ) -> None:
        """An error here must never keep a car from charging: without a
        plan it starts at midnight. Logged once."""
        try:
            charger.night_hold = self._update(charger_id, charger, control, cars, fuse_a, now)
            self._failed.discard(charger_id)
        except Exception:  # noqa: BLE001
            charger.night_hold = False
            charger.daily_car_full = False
            self.plans.pop(charger_id, None)
            self._followed.discard(charger_id)
            if charger_id not in self._failed:
                LOGGER.exception("Night plan for %s failed", charger_id)
                self._failed.add(charger_id)

    def _update(
        self,
        charger_id: str,
        charger: ChargerInputs,
        control: ChargerControl,
        cars: CarSessions,
        fuse_a: float | None,
        now: datetime,
    ) -> bool:
        car = cars.current_car(self._entry, charger_id)
        car_state = cars.states.get(charger_id) or CarState()
        charger.daily_car_full = is_daily_car_full(control, car, car_state)
        signature = order_signature(charger, control, car, cars.session(charger_id).stated_at)
        plan = self.plans.get(charger_id)
        if plan is None or not keep_plan(
            plan, self._signatures.get(charger_id), signature, charger, control, now
        ):
            prices = night_prices(self._hass, self._entry, planned_night(control, now), now)
            plan = plan_night(charger, control, car, car_state, prices, fuse_a, now)
        if charger.state not in (None, CHARGER_STATE_UNKNOWN):
            self._signatures[charger_id] = signature
        followed = is_followed(plan, charger, control)
        if followed and _is_running(plan, now) and is_behind(plan, charger, control, car, car_state, now):
            prices = night_prices(self._hass, self._entry, now.date(), now)
            plan = replan_rest(plan, charger, control, car, car_state, prices, now)
        self.plans[charger_id] = plan
        if followed:
            self._followed.add(charger_id)
        else:
            self._followed.discard(charger_id)
        return night_hold(plan, charger, control, now)

    def followed_periods(self, charger_id: str) -> list[dict] | None:
        """For the card: when the night's charge runs, as of the latest run."""
        plan = self.plans.get(charger_id)
        return plan.periods if plan is not None and charger_id in self._followed else None


    def waits_for_prices(self, charger_id: str) -> bool:
        """For the card: the cheapest hours can't be chosen before the
        night's prices are out."""
        plan = self.plans.get(charger_id)
        return plan is not None and plan.state == PLAN_WAITING

    def midnight_reason(self, charger_id: str) -> str | None:
        """For the card: why the night's charge doesn't get the cheapest
        hours -- None when it does, or the user chose midnight."""
        plan = self.plans.get(charger_id)
        if plan is None or plan.state != PLAN_MIDNIGHT or plan.reason == REASON_CHOSEN:
            return None
        return plan.reason


class PwMngtCarNightPlanSensor(SensorEntity):
    """Issue #198: the night plan per charger -- only shows NightPlanner's."""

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
        self._charger_id = charger["id"]
        self._controller = controller
        self._shown: NightPlan | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._controller.async_add_run_listener(self._handle_run))

    @callback
    def _handle_run(self) -> None:
        plan = self._controller.planner.plans.get(self._charger_id)
        if plan is None or plan == self._shown:
            return
        self._shown = plan
        self._attr_native_value = plan.state
        self._attr_extra_state_attributes = {
            key: value for key, value in asdict(plan).items() if key != "state"
        }
        self.async_write_ha_state()
