"""Battery plan (issue #122): battery_data's minimum-SoC rules laid out hour
by hour, from local midnight today to midnight tomorrow -- for the
battery plan card (www/pwm-cards.js, pwm-battery-plan-card), which shows
today 00:00 to tomorrow 06:00, or tomorrow on its own (issue #123).

Not a Node-RED port: Node-RED (and data/battery_data.py, its port) only
works out the minimum SoC for *now*. The hours ahead are worked out by
running the very same calculate_battery_data() once per hour on the
inputs that hour is expected to have, so the rules exist in one place
only -- this module holds no rule of its own, only the assumptions about
the future:
- the SoC rises evenly towards the charge target in a planned grid
  charge hour (Battery charge status: hour_N, charge_target; issue #75's
  today_charge_hours) and ends at the hour's floor in a sale hour (#64);
  issue #167: in every other hour it follows the solar forecast less the
  house's average consumption for the hour (SocForecast) -- never above
  100 % and never under the hour's floor (or the SoC, when that is
  lower: the battery holds, the grid covers the house). Without the
  numbers (no battery size) it stays where it is, as before #167;
- issue #237: a charge hour the SoC enters at or above its target doesn't
  charge; the plan stands until its last hour is over, and a battery below
  the target then is charged in the night's next hour (issue #22's
  extension), as battery_charge_level does (night_plan_done());
- the hour's price is Strømligning's for that hour (with the surcharge);
- no car charges, nothing is blocked, the battery command is "internal"
  (a planned charge hour: charge_now_100);
- today's day plan, sale and PV release are the ones battery_data keeps
  in its ledger; tomorrow's day plan (issue #123) and sale come from
  Battery charge status, and tomorrow has no PV release (#71 plans it at
  06:00 that morning, from that day's solar forecast).

The hours after midnight are only worked out once tomorrow's real prices
are known (~13:00) -- before that they are "unknown", since the night
charge isn't planned yet and the night price protection can't be known.

It is a plan, not a promise: a car, a blocked charge, the Kostal steps
(#1) and the SoC itself change it. It never feeds back into the control:
battery_data calls it after its own run, on copies, inside a try/except.

Each hour: {"start": ISO time, "rule": a RULE_* key (or "unknown"),
"floor": min SoC % or None, "planned": bool} -- plus, for a planned
hour, "soc": the SoC it assumes (issue #123); and price,
held_points, cell_price_min, cell_price_max and margin for the night
price protection (MinSocRule.as_dict()). Past hours carry what was
recorded for them during the day and no floor: the card draws the
Recorder history there.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from .battery_charge_decision import TONIGHT_START_HOUR
from .battery_data import (
    BatteryInputs,
    BatteryLedger,
    MinSocRule,
    calculate_battery_data,
    charge_day_plan,
)

RULE_UNKNOWN = "unknown"

_PLAN_HOURS = 2 * 24  # today 00:00 to tomorrow 24:00
# The minute a planned hour is worked out for (battery_data rounds to the
# quarter; mid-hour keeps the charge curve between its hourly points).
_PLANNED_MINUTE = 30
# A night charge is only extended before this hour (battery_charge_level).
_NIGHT_END_HOUR = 6
_COMMAND_INTERNAL = "internal"
_COMMAND_CHARGE = "charge_now_100"
# The commands a grid charge runs under -- its hour doesn't follow the
# forecast (issue #167).
_CHARGING_COMMANDS = frozenset({"charge_now_25", "charge_now_50", "charge_now_75", "charge_now_100"})
_STATUS_YES_TODAY = "yes_today"
_STATUS_YES_TOMORROW = "yes_tomorrow"


@dataclass
class SocForecast:
    """Issue #167: what the SoC estimate needs -- kWh per hour.

    pv_today/pv_tomorrow: Solcast's normal forecast for 06-16 (solar_data's
    pv_forecast_hourly_6_17_today/_tomorrow); evening_need: what the
    battery covers 17-23 (evening_hourly_need(), already net of the PV
    17-21); day_need: the house 06-16; night_need_per_hour: 00-05. The
    same consumption serves today and tomorrow."""

    pv_today: dict[int, float]
    pv_tomorrow: dict[int, float]
    day_need: dict[int, float]
    evening_need: dict[int, float]
    night_need_per_hour: float
    battery_size: float
    battery_factor: float

    def change(self, hour: int, is_today: bool) -> float:
        """The SoC points the hour adds (PV surplus) or takes (the house)."""
        pv = (self.pv_today if is_today else self.pv_tomorrow).get(hour, 0.0)
        if hour in self.evening_need:
            need = self.evening_need[hour]
        elif hour in self.day_need:
            need = self.day_need[hour]
        else:
            need = self.night_need_per_hour
        net = pv - need
        # The battery factor is SoC kWh per house kWh -- a charge gets it
        # the other way round.
        kwh = net / self.battery_factor if net > 0 else net * self.battery_factor
        return kwh / self.battery_size * 100


def follow_forecast(soc: float, points: float, floor: float, share: float = 1.0) -> float:
    """Issue #167: the SoC after (a share of) an hour of PV and house --
    at most 100, and never under the floor (or the SoC, when lower)."""
    after = soc + points * share
    if points >= 0:
        return min(100.0, max(soc, after))
    return max(after, min(floor, soc))


@dataclass
class DayChargePlan:
    """One day's plan from the night charge (Battery charge status)."""

    # Hours (0-23) of that day with a planned grid charge, and the SoC (%)
    # they charge to; None = no level known.
    charge_hours: list[int] = field(default_factory=list)
    charge_target: float | None = None
    # Issue #75: charge_target is today_charge_pct on top of the SoC when the
    # first hour starts, so the SoC can't already be at it.
    target_follows_soc: bool = False
    # The charge hours after midnight that go on towards the same target --
    # tonight's hours (issue #159) only take their share of it.
    hours_after: int = 0
    # Issue #64: that day's sale hours and the SoC each stops at -- only
    # used for tomorrow (today's are in battery_data's ledger).
    sale_hours: list[int] = field(default_factory=list)
    sale_floors: list[float] = field(default_factory=list)
    # Issue #123: that day's day plan (charge_day_plan()) -- only used for
    # tomorrow (today's is in battery_data's ledger); None = no plan.
    day_plan: tuple[list[int], float, dict[int, float]] | None = None


def day_charge_plans(
    status: str | None, attributes: dict[str, Any], today: str, soc: float
) -> tuple[DayChargePlan, DayChargePlan]:
    """(today's, tomorrow's) DayChargePlan from Battery charge status:
    "yes_today" is today's own plan, "yes_tomorrow" the one for tomorrow
    (the night after midnight); issue #75's today_charge_hours are today's
    either way and charge today_charge_pct on top of the SoC."""
    today_plan, tomorrow_plan = DayChargePlan(), DayChargePlan()
    flagged = [h for h in range(24) if attributes.get(f"hour_{h}") is True]
    target = _float(attributes.get("charge_target"))
    if status == _STATUS_YES_TODAY:
        today_plan.charge_hours, today_plan.charge_target = flagged, target
    elif status == _STATUS_YES_TOMORROW:
        tomorrow_plan.charge_hours, tomorrow_plan.charge_target = flagged, target
        tomorrow_plan.day_plan = charge_day_plan(attributes)
        hours = _ints(attributes.get("sale_hours"))
        floors = attributes.get("sale_floors")
        if isinstance(floors, list) and len(floors) == len(hours):
            try:
                tomorrow_plan.sale_hours = hours
                tomorrow_plan.sale_floors = [float(v) for v in floors]
            except (TypeError, ValueError):
                tomorrow_plan.sale_hours, tomorrow_plan.sale_floors = [], []
    if attributes.get("today_charge_date") == today:
        moved = _ints(attributes.get("today_charge_hours"))
        if moved:
            today_plan.charge_hours = sorted(set(today_plan.charge_hours) | set(moved))
            if today_plan.charge_target is None:
                # Issue #159: tonight's hours go to the night's target.
                if target is not None and any(h >= TONIGHT_START_HOUR for h in moved):
                    today_plan.charge_target = target
                    today_plan.hours_after = len(tomorrow_plan.charge_hours)
                else:
                    pct = _float(attributes.get("today_charge_pct")) or 0.0
                    today_plan.charge_target = min(100.0, soc + pct)
                    today_plan.target_follows_soc = True
    return today_plan, tomorrow_plan


def plan_battery_day(
    inputs: BatteryInputs,
    ledger: BatteryLedger,
    min_soc_now: float,
    rule_now: MinSocRule,
    today_plan: DayChargePlan,
    tomorrow_plan: DayChargePlan,
    prices_today: dict[int, float],
    prices_tomorrow: dict[int, float],
    past: dict[int, dict[str, Any]],
    forecast: SocForecast | None = None,
) -> list[dict[str, Any]]:
    """The plan, one entry per hour -- see the module docstring. inputs and
    ledger are this run's (the ledger after it); neither is changed."""
    now = inputs.now
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    current = now.hour
    soc = inputs.battery_soc
    entries: list[dict[str, Any]] = []
    # Tomorrow's plan is over: its target was reached (night_plan_done()).
    night_charge_done = False
    for offset in range(_PLAN_HOURS):
        is_today = offset < 24
        hour = offset % 24
        # Local wall-clock hours; a DST day is shown as 24 plain hours.
        start = (midnight + timedelta(days=offset // 24)).replace(hour=hour)
        if is_today and hour < current:
            entries.append({**past.get(hour, {"rule": None}), "start": start.isoformat(), "floor": None, "planned": False})
            continue
        if is_today and hour == current:
            entries.append(
                {**rule_now.as_dict(), "start": start.isoformat(), "floor": round(min_soc_now), "planned": False}
            )
            if forecast is not None and inputs.battery_command not in _CHARGING_COMMANDS and not ledger.selling:
                # The rest of this hour.
                soc = follow_forecast(soc, forecast.change(hour, True), min_soc_now, 1 - now.minute / 60)
            continue
        prices = prices_today if is_today else prices_tomorrow
        price = prices.get(hour)
        if price is None:
            entries.append({"rule": RULE_UNKNOWN, "start": start.isoformat(), "floor": None, "planned": True})
            continue

        plan = today_plan if is_today else tomorrow_plan
        at_target = (
            plan.charge_target is not None
            and not plan.target_follows_soc
            and round(soc) >= plan.charge_target
        )
        charging = hour in plan.charge_hours and not at_target and not night_charge_done
        if not is_today and plan.charge_hours and hour > max(plan.charge_hours):
            if at_target:
                night_charge_done = True
            # The SoC fell below the target during the last planned hour.
            charging = hour < _NIGHT_END_HOUR and plan.charge_target is not None and not night_charge_done
        if charging and plan.charge_target is not None and soc < plan.charge_target:
            left = sum(1 for h in plan.charge_hours if h >= hour) + plan.hours_after
            soc = soc + (plan.charge_target - soc) / max(left, 1)
            if not is_today and round(soc) >= plan.charge_target:
                night_charge_done = True
        hour_inputs = replace(
            inputs,
            now=start.replace(minute=_PLANNED_MINUTE),
            # Whole points, as the battery reports it: the ledger drops a whole
            # cell for a part of one, so a fractional SoC lost a cell an hour
            # and the night protection sank under the SoC.
            battery_soc=round(soc),
            electricity_price=price,
            battery_command=_COMMAND_CHARGE if charging else _COMMAND_INTERNAL,
            charge_status=inputs.charge_status if is_today else (_STATUS_YES_TODAY if plan.charge_hours else ""),
            charger_states=[],
            car_charging_lock=False,
            car_battery_stop_soc=None,
            grid_feeds_battery=False,
            # Today: the day plan and sale in the ledger. Tomorrow: its own
            # (the ledger's are today's and drop at midnight).
            day_plan_hours=None if is_today or plan.day_plan is None else plan.day_plan[0],
            day_plan_reserve=None if is_today or plan.day_plan is None else plan.day_plan[1],
            day_plan_floors=None if is_today or plan.day_plan is None else plan.day_plan[2],
            day_plan_from_charge=not is_today and plan.day_plan is not None,
            sale_hours=None if is_today else plan.sale_hours,
            sale_floors=None if is_today else plan.sale_floors,
            sale_target=None if is_today or not plan.sale_hours else plan.charge_target,
            night_charge_target=None if is_today or not plan.charge_hours else plan.charge_target,
            night_charge_last_hour=None if is_today else max(plan.charge_hours, default=None),
            pv_release=None,
        )
        min_soc, ledger, _forced, _behind, rule = calculate_battery_data(hour_inputs, ledger)
        entries.append(
            {**rule.as_dict(), "start": start.isoformat(), "floor": min_soc, "planned": True, "soc": round(soc)}
        )
        if ledger.selling:
            # The sale runs the battery down to the hour's floor.
            soc = min(soc, float(min_soc))
            ledger = replace(ledger, selling=False)
        elif forecast is not None and not charging:
            soc = follow_forecast(soc, forecast.change(hour, is_today), float(min_soc))
    return entries


def recorded_hour(entry: dict[str, Any]) -> dict[str, Any]:
    """What is kept of the current hour's entry for the rest of the day
    (the past hours' rule and its numbers, without time and floor)."""
    return {k: v for k, v in entry.items() if k not in ("start", "floor", "planned")}


def _float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _ints(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    try:
        return [int(v) for v in value]
    except (TypeError, ValueError):
        return []
