"""How much of the main fuse the cars' night charge leaves the house battery
in each hour (issue #198 step 3a). "Battery charge status" counts its charge
hours with it, and "Battery command" the planned hours still to come.

No Node-RED counterpart: its battery plan counted on the whole fuse.

Rules (Claus 2026-12-18 / 2026-12-24):
- In the hours a car is planned to charge (data/car_night_plan.py), the
  battery counts on the level that fits next to it -- the power budget's own
  rules (allocate()): the car first, but the battery keeps its lowest level
  when there is room for it. An hour without that room doesn't count.
- A charge "From midnight", or one whose need isn't known, is counted until
  it has filled the car's whole battery, at the latest at 06.
- Only a car that is plugged in has a night plan and counts.
- Only with "Charger control" on and the fuse known -- as the budget.

An hour's share is the part of the battery's normal charge ("Charge 75",
what the plan counts an hour as) it can do: 1 without a car. Hours without
a car are left out, so without cars every plan is as before.

Not included: "Charge now" running into the night, a solar charge, and a
charge Enkel Energi runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .power_budget import BatteryWish, CarWish, allocate

# The levels the battery charges at by itself; the plan counts on the first.
_LEVELS = (75, 50, 25)
# A period starts and ends at any minute: each hour is counted in slices.
_SLICE_MINUTES = 5
# An hour with less of the battery's charge than this isn't counted on.
MIN_SHARE = 0.05


@dataclass(frozen=True)
class CarNight:
    """One car's planned charge: what it draws, and when."""

    wish: CarWish
    spans: tuple[tuple[datetime, datetime], ...]


def car_spans(
    periods: list[dict],
    midnight: datetime,
    power_kw: float,
    kwh: float | None,
    battery_kwh: float | None,
    missing_kwh: float,
    night_end_hour: int,
) -> tuple[tuple[datetime, datetime], ...]:
    """When a night plan's charge runs. An open period (from midnight) lasts
    until the car has what it needs -- unknown: its whole battery, or the
    night -- and never past night_end_hour. What doesn't fit in the plan
    (missing_kwh) is charged right after its last period."""
    spans = []
    for period in periods:
        start = datetime.fromisoformat(period["start"])
        if period.get("end") is not None:
            spans.append((start, datetime.fromisoformat(period["end"])))
            continue
        end = midnight + timedelta(hours=night_end_hour)
        need = kwh if kwh is not None else battery_kwh
        if need is not None and power_kw > 0:
            end = min(end, start + timedelta(hours=need / power_kw))
        if end > start:
            spans.append((start, end))
    if spans and missing_kwh > 0 and power_kw > 0:
        start, end = spans[-1]
        spans[-1] = (start, end + timedelta(hours=missing_kwh / power_kw))
    return tuple(spans)


def battery_hour_shares(
    midnight: datetime,
    cars: list[CarNight],
    fuse_a: float | None,
    max_charge_w: float,
    house_kwh: dict[int, float],
) -> dict[int, float]:
    """Hour (0-23) -> the battery's share of it, for the hours a car charges
    in. house_kwh is the house's expected use per hour, spread evenly over
    the three phases."""
    if not cars or not fuse_a or max_charge_w <= 0:
        return {}
    battery = BatteryWish(levels=_LEVELS, max_charge_w=max_charge_w)
    known: dict[tuple[int, tuple[str, ...]], float] = {}

    def level_share(hour: int, charging: list[CarNight]) -> float:
        key = (hour, tuple(car.wish.charger_id for car in charging))
        if key not in known:
            load_a = max(house_kwh.get(hour, 0.0), 0.0) * 1000 / 3 / 230
            allocation = allocate(fuse_a, (load_a, load_a, load_a), battery, [car.wish for car in charging])
            level = allocation.battery_pct if allocation is not None else None
            known[key] = (level or 0) / _LEVELS[0]
        return known[key]

    slices = 60 // _SLICE_MINUTES
    shares: dict[int, float] = {}
    for hour in range(24):
        total = 0.0
        with_car = False
        for index in range(slices):
            at = midnight + timedelta(hours=hour, minutes=(index + 0.5) * _SLICE_MINUTES)
            charging = [car for car in cars if any(start <= at < end for start, end in car.spans)]
            with_car = with_car or bool(charging)
            total += level_share(hour, charging) if charging else 1.0
        if with_car:
            shares[hour] = round(total / slices, 2)
    return shares


def share_of(shares: dict[int, float] | None, hour: int) -> float:
    return (shares or {}).get(hour, 1.0)


def pick_hours(
    hours: list[tuple[int, float]], needed: float, shares: dict[int, float] | None
) -> list[tuple[int, float]]:
    """The first of hours ((hour, price), cheapest first) that together are
    worth `needed` whole charge hours."""
    picked: list[tuple[int, float]] = []
    got = 0.0
    for item in hours:
        if got >= needed - 1e-9:
            break
        share = share_of(shares, item[0])
        if share < MIN_SHARE:
            continue
        picked.append(item)
        got += share
    return picked


def average_price(hours: list[tuple[float, float]]) -> float:
    """The average of (price, share), by what each hour charges."""
    total = sum(share for _price, share in hours)
    return sum(price * share for price, share in hours) / total if total else 0.0


def shares_differ(first: dict[int, float], second: dict[int, float]) -> bool:
    """Whether a plan made with one would look different with the other --
    not for the minutes a car's data moves its period by."""
    return any(
        abs(share_of(first, hour) - share_of(second, hour)) >= 0.1 for hour in {*first, *second}
    )
