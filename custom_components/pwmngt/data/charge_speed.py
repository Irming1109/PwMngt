"""Whether the battery's automatic night charge should run slower (issue
#222) or faster (issue #221) than "Charge 75". Used by data/battery_charge_level.py; the losses
are measured by data/consumption_data.py once a day.

No Node-RED counterpart: "Bestem ladeeffekt" always charges at "Charge 75"
when the fuse has room.

Why: on some inverters the charge loss grows faster than the power. Claus's
Growatt (2026-12-26) buys 4.5 % more than the battery gets at "Charge 50"
and 7.0 % more at "Charge 75", so charging slower in more hours is cheaper
as long as the extra hours cost nearly the same. Rene's Kostal loses 2-3 %
at every level, so there it never pays. Hence each installation measures its
own loss, and there is no setting (Claus 2026-12-26).

Rules:
- Loss = PV + grid + battery - house, from Recorder's 5-minute statistics,
  as the median per charge level. The inverter's use while nothing happens
  ("idle") is taken off -- it runs all night either way.
- At the start of each night hour (0-5) the rest of the charge is priced two
  ways: "Charge 75" in the cheapest planned hours, and the cheapest mix of
  "Charge 50" and "Charge 75" in the planned hours and the night's free ones.
  The mix is used when it saves at least MIN_SAVING_KR -- and, once used, for
  the rest of that night while it saves anything.
- Only while the hours after this one can finish the charge at "Charge 75"
  with RESERVE_HOURS to spare; otherwise the normal rules decide.
- Without a (recent) measurement of "Charge 50", a planned hour may run at it
  to measure it, when that costs at most LEARN_MAX_COST_KR.
- In a night a car charges (Claus 2026-12-29: in winter that is nearly every
  night): "Charge 50" only in the hours without a car. An hour with one runs
  at up to "Charge 75", as the fuse allows, and counts as the part of an hour
  the car leaves the battery (battery_car_room.py) -- also in the reserve.

"Charge 100" (issue #221, Claus 2026-12-26) -- a big charge the cheap hours
are too few for: on 2026-12-27 Claus's battery needed 70 kWh, and the hours
after 06 cost twice the night's:
- An hour runs at "Charge 100" when what it charges on top of "Charge 75"
  replaces dearer planned hours, and that saves at least BOOST_MIN_SAVING_KR
  over the night -- once used, for the rest of the night while it saves
  anything. Most nights have hours enough and stay at "Charge 75".
- Never in an hour a car charges in; the car's other hours don't matter.
- Its loss is measured like the other levels'. Until then it is taken to
  grow with the square of the power, which is more than Claus's 20 minutes
  of "Charge 100" showed (1.31 against 1.14 kW), so it is never too cheap.
- The main fuse still decides what the hour really runs at.

Not counted: the house's own use in a charge hour (the grid covers it then)
-- the hours it matters between cost within a few percent of each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median

from .battery_car_room import MIN_SHARE, share_of

SLOW = 50
FAST = 75
BOOST = 100
_COMMANDS = {"charge_now_50": SLOW, "charge_now_75": FAST, "charge_now_100": BOOST}
_CHARGE_PREFIX = "charge_now_"

# How far back the losses are measured: Recorder keeps its 5-minute
# statistics as long as its history (default 10 days).
MEASURE_DAYS = 10
PERIOD_SECONDS = 5 * 60
# The power needs a moment to settle after a new command.
_SETTLE_SECONDS = 120
# Fewer 5-minute periods than this aren't a measurement.
MIN_PERIODS = 20
# Less PV than this (W) counts as night, and less battery power as idle.
_MAX_PV_W = 20.0
_IDLE_BATTERY_W = 150.0
# Periods whose power is further from the level's median are left out: the
# fuse, a tapering battery.
_POWER_TOLERANCE = 0.05
# kWh bought per kWh into the battery outside this is a measuring error.
_FACTOR_RANGE = (1.0, 1.25)
# "Charge 50" is measured again when its last measurement is this old.
_RELEARN_AFTER = timedelta(days=90)

MIN_SAVING_KR = 0.25
# Issue #221 (Claus 2026-12-26): "Charge 100" only on the nights it matters.
BOOST_MIN_SAVING_KR = 1.0
RESERVE_HOURS = 1
LEARN_MAX_COST_KR = 0.10
# The same margin the charge hours are planned with -- for the reserve only.
_CHARGETIME_SAFETY_MARGIN = 1.10


# ---------------------------------------------------------------------------
# Measuring the loss per level.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PowerPeriod:
    """One 5-minute period's average powers (W); battery_w is positive while
    it charges. command: the battery command that ran all through it."""

    command: str
    pv_w: float
    grid_w: float
    battery_w: float
    house_w: float

    @property
    def loss_w(self) -> float:
        return self.pv_w + self.grid_w - self.battery_w - self.house_w


def command_at(changes: list[tuple[float, str]], start: float) -> str | None:
    """The command that ran through the whole 5-minute period from start, and
    had settled before it; None when it changed. changes: (epoch second,
    command) in time order."""
    current: tuple[float, str] | None = None
    for at, command in changes:
        if at >= start + PERIOD_SECONDS:
            break
        current = (at, command)
    if current is None or current[0] > start - _SETTLE_SECONDS:
        return None
    return current[1]


def measure_losses(
    periods: list[PowerPeriod], max_charge_w: float, today: date, previous: dict | None
) -> dict | None:
    """Consumption data's "charge_losses" attribute: max_charge_w, idle_w and
    per measured level its power_w, loss_w, periods and date. A level this
    run can't measure keeps its previous measurement, unless Battery max
    charge effect has changed since (the levels are shares of it)."""
    result: dict = {"max_charge_w": max_charge_w, "idle_w": None}
    if previous and previous.get("max_charge_w") == max_charge_w:
        result = dict(previous)
    night = [p for p in periods if p.pv_w <= _MAX_PV_W]
    idle = [
        p.loss_w
        for p in night
        if not p.command.startswith(_CHARGE_PREFIX) and abs(p.battery_w) <= _IDLE_BATTERY_W
    ]
    if len(idle) >= MIN_PERIODS:
        result["idle_w"] = round(max(median(idle), 0.0))
    for command, level in _COMMANDS.items():
        rows = [p for p in night if p.command == command and p.battery_w > _IDLE_BATTERY_W]
        if not rows:
            continue
        power = median(p.battery_w for p in rows)
        rows = [p for p in rows if abs(p.battery_w - power) <= power * _POWER_TOLERANCE]
        if len(rows) < MIN_PERIODS:
            continue
        result[f"charge_{level}"] = {
            "power_w": round(median(p.battery_w for p in rows)),
            "loss_w": round(median(p.loss_w for p in rows)),
            "periods": len(rows),
            "date": today.isoformat(),
        }
    return result if len(result) > 2 or result["idle_w"] is not None else None


@dataclass(frozen=True)
class LevelCost:
    """What one hour at a level gives the battery, and what it buys."""

    battery_kwh: float
    grid_kwh: float

    @property
    def factor(self) -> float:
        return self.grid_kwh / self.battery_kwh


def level_cost(losses: dict | None, level: int, max_charge_w: float | None) -> LevelCost | None:
    """A level's measured cost, None when it isn't measured (or makes no
    sense, or was measured with another Battery max charge effect)."""
    if not losses or not max_charge_w or losses.get("max_charge_w") != max_charge_w:
        return None
    measured = losses.get(f"charge_{level}")
    idle_w = losses.get("idle_w")
    if not measured or idle_w is None:
        return None
    power_w = measured["power_w"]
    cost = LevelCost(power_w / 1000, (power_w + measured["loss_w"] - idle_w) / 1000)
    return cost if _FACTOR_RANGE[0] <= cost.factor <= _FACTOR_RANGE[1] else None


def boost_cost(losses: dict | None, max_charge_w: float | None) -> LevelCost | None:
    """Issue #221: "Charge 100"'s cost -- measured, or estimated from
    "Charge 75" with a loss that grows with the square of the power."""
    measured = level_cost(losses, BOOST, max_charge_w)
    if measured is not None:
        return measured
    fast = level_cost(losses, FAST, max_charge_w)
    if fast is None:
        return None
    ratio = BOOST / FAST
    battery_kwh = fast.battery_kwh * ratio
    loss_kwh = (fast.grid_kwh - fast.battery_kwh) * ratio**2
    return LevelCost(battery_kwh, battery_kwh + loss_kwh)


def needs_learning(losses: dict | None, today: date) -> bool:
    """"Charge 50" was never measured, or long ago."""
    measured = (losses or {}).get(f"charge_{SLOW}")
    if not measured:
        return True
    return today - date.fromisoformat(measured["date"]) > _RELEARN_AFTER


# ---------------------------------------------------------------------------
# Choosing the level.
# ---------------------------------------------------------------------------


def _fill(chunks: list[tuple[float, int, int, float]], need_kwh: float) -> tuple[dict[int, int], float, float]:
    """Take the cheapest chunks -- (kr per battery kWh, hour, level, kWh) --
    until need_kwh is covered: hour -> level, the cost, and what is left."""
    levels: dict[int, int] = {}
    cost = 0.0
    for price, hour, level, kwh in sorted(chunks):
        if need_kwh <= 1e-6:
            break
        used = min(kwh, need_kwh)
        levels[hour] = max(levels.get(hour, 0), level)
        cost += used * price
        need_kwh -= used
    return levels, cost, max(need_kwh, 0.0)


def _reserve_ok(
    hour: int,
    given_kwh: float,
    hours: dict[int, float],
    need_kwh: float,
    fast_kwh: float,
    car_shares: dict[int, float] | None,
) -> bool:
    """The hours after this one can finish the charge at "Charge 75", with
    RESERVE_HOURS to spare -- an hour a car charges in counts as its share."""
    left = max(need_kwh * _CHARGETIME_SAFETY_MARGIN - given_kwh, 0.0)
    after = sum(share_of(car_shares, other) for other in hours if other > hour)
    return (after - RESERVE_HOURS) * fast_kwh >= left


def choose_level(
    hour: int,
    planned: dict[int, float],
    free: dict[int, float],
    need_kwh: float,
    slow: LevelCost | None,
    fast: LevelCost | None,
    running: bool,
    car_shares: dict[int, float] | None = None,
) -> int | None:
    """The level (%) for this hour -- 0 = leave it out for cheaper hours --
    or None when the normal rules are to decide. planned: the plan's charge
    hours from this one on -> price; free: the night's other hours. running:
    the slower charge was already chosen earlier tonight. car_shares: the
    hours a car charges in -> how much of a "Charge 75" hour is left for the
    battery."""
    cars = car_shares or {}
    hours = {**free, **planned}
    if slow is None or fast is None or need_kwh <= 0 or not planned or hour not in hours:
        return None
    # A price of 0 or less turns the losses into a gain -- not this rule's.
    if min(hours.values()) <= 0:
        return None
    extra_kwh = fast.battery_kwh - slow.battery_kwh
    if extra_kwh <= 0:
        return None
    extra_factor = (fast.grid_kwh - slow.grid_kwh) / extra_kwh
    if extra_factor <= slow.factor:
        return None  # The loss doesn't grow with the power.

    _, normal_cost, missing = _fill(
        [
            (price * fast.factor, h, FAST, fast.battery_kwh * share_of(cars, h))
            for h, price in planned.items()
        ],
        need_kwh,
    )
    if missing:
        # The night's extension (#22/#157) is needed: no time to spare.
        return None
    chunks = []
    for h, price in hours.items():
        if h in cars:
            if cars[h] >= MIN_SHARE:
                chunks.append((price * fast.factor, h, FAST, fast.battery_kwh * cars[h]))
            continue
        chunks.append((price * slow.factor, h, SLOW, slow.battery_kwh))
        chunks.append((price * extra_factor, h, FAST, extra_kwh))
    levels, cost, _ = _fill(chunks, need_kwh)
    saving = normal_cost - cost
    if saving < (0.005 if running else MIN_SAVING_KR):
        return None
    level = levels.get(hour, 0)
    given = {0: 0.0, SLOW: slow.battery_kwh, FAST: fast.battery_kwh * share_of(cars, hour)}[level]
    return level if _reserve_ok(hour, given, hours, need_kwh, fast.battery_kwh, cars) else None


def choose_boost(
    hour: int,
    planned: dict[int, float],
    need_kwh: float,
    fast: LevelCost | None,
    boost: LevelCost | None,
    car_shares: dict[int, float],
    night_end_hour: int,
    running: bool,
) -> bool:
    """Issue #221: whether this hour is to run at "Charge 100". planned: as
    in choose_level(). car_shares: the hours a car charges in -> how much of
    a "Charge 75" hour is left for the battery. running: "Charge 100" was
    already chosen earlier tonight."""
    if fast is None or boost is None or need_kwh <= 0 or hour not in planned or hour in car_shares:
        return False
    # As in choose_level(): a price of 0 or less isn't this rule's.
    if min(planned.values()) <= 0:
        return False
    extra_kwh = boost.battery_kwh - fast.battery_kwh
    if extra_kwh <= 0:
        return False
    extra_factor = (boost.grid_kwh - fast.grid_kwh) / extra_kwh
    normal = [
        (price * fast.factor, h, FAST, fast.battery_kwh * car_shares.get(h, 1.0))
        for h, price in planned.items()
    ]
    extra = [
        (price * extra_factor, h, BOOST, extra_kwh)
        for h, price in planned.items()
        if h < night_end_hour and h not in car_shares
    ]
    # What the planned hours can't charge costs at least the dearest of them.
    dearest = max(planned.values()) * fast.factor
    _, normal_cost, normal_missing = _fill(normal, need_kwh)
    levels, cost, missing = _fill(normal + extra, need_kwh)
    saving = normal_cost - cost + (normal_missing - missing) * dearest
    if saving < (0.005 if running else BOOST_MIN_SAVING_KR):
        return False
    return levels.get(hour) == BOOST


def may_learn(
    hour: int,
    planned: dict[int, float],
    free: dict[int, float],
    need_kwh: float,
    fast: LevelCost | None,
    car_shares: dict[int, float] | None = None,
) -> bool:
    """Whether this hour, which would run at "Charge 75", can run at "Charge
    50" to measure it: no car charges in it, there is a full hour's charge
    left, time to spare, and what is moved to the cheapest unused hour costs
    next to nothing. car_shares: as in choose_level()."""
    cars = car_shares or {}
    if fast is None or hour not in planned or hour in cars or need_kwh < fast.battery_kwh:
        return False
    hours = {**free, **planned}
    slow_kwh = fast.battery_kwh * SLOW / FAST
    if not _reserve_ok(hour, slow_kwh, hours, need_kwh, fast.battery_kwh, cars):
        return False
    moved_kwh = fast.battery_kwh - slow_kwh
    left_kwh = need_kwh - fast.battery_kwh
    for price, later in sorted((price, h) for h, price in hours.items() if h > hour):
        room_kwh = fast.battery_kwh * share_of(cars, later)
        if left_kwh > 1e-6:
            # An hour the rest of the charge fills anyway.
            left_kwh -= room_kwh
        elif room_kwh >= moved_kwh:
            return moved_kwh * (price - planned[hour]) <= LEARN_MAX_COST_KR
    return False


def periods_from_statistics(
    means: dict[str, dict[int, float]],
    changes: list[tuple[float, str]],
    ids: dict[str, str],
) -> list[PowerPeriod]:
    """The 5-minute periods with all four powers and one settled command.
    means: entity_id -> period start (epoch second) -> W; ids: "pv", "grid",
    "battery" (positive = discharging) and "house" -> entity_id."""
    periods = []
    for start, battery_w in means.get(ids["battery"], {}).items():
        values = [means.get(ids[key], {}).get(start) for key in ("pv", "grid", "house")]
        command = command_at(changes, start)
        if command is None or None in values:
            continue
        pv_w, grid_w, house_w = values
        periods.append(PowerPeriod(command, pv_w, grid_w, -battery_w, house_w))
    return periods


def measure_start(now: datetime, max_charge_changed: datetime | None) -> datetime:
    """From when the losses are measured: a new Battery max charge effect
    makes the levels before it another power."""
    start = now - timedelta(days=MEASURE_DAYS)
    return max(start, max_charge_changed) if max_charge_changed is not None else start
