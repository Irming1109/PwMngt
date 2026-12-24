"""Power budget (issue #196): one shared budget on the main fuse for the
grid power the house battery and the ordered car charges draw. No
Node-RED port -- Node-RED let the battery charge first and the cars take
what was left; PwMngt now gives the cars the room first (Claus
2026-12-15/17).

Rules (Claus 2026-12-17):
- The limit is tariff fuse x BUDGET_FACTOR (0.85) on every phase, the same
  for the battery and the cars. The fast fuse cut above 0.95 (#199) stays.
- Ordered car charges ("Charge now", "Charge tonight", the daily charge)
  come first -- by "Charger priority" when both chargers have one. When
  there is room for the battery's lowest level ("Charge 25") next to them,
  the battery keeps it and the cars get the rest up to "Charger max load";
  what is left goes to the battery in its steps. When there isn't room for
  both, the cars win and the battery pauses -- the night plan (#157) then
  takes the shortfall in the cheapest free night hours.
- The battery's level is held for LEVEL_HOLD after it changed, and a new
  one must be asked for LEVEL_CONFIRM in a row -- unless a phase is over
  fuse x 0.95 or a car waits to start.
- A solar charge isn't part of the budget (it charges on surplus); its
  current stays in the measured loads.
- Only while "Charger control" is on -- without it PwMngt can't steer the
  cars, and the battery checks the fuse on its own as before.
- Phases: the battery and a 3-phase car load all three phases, and a
  2-phase car is counted on all three -- which two isn't known. A 1-phase
  car loads the house phase PwMngt has learned for it (HousePhaseLearner);
  before that, every phase it could be on is tried -- the car gets the
  best of them (a charge is never held back for a phase it may not use),
  the battery the worst.
- Issue #220 (Claus 2026-12-24): what is running counts with what it
  measurably draws, not with what it is set to -- the battery's running
  level (level_amps()) and the cars' share of their set current
  (car_draw_share()). At Rene's a car set to 16 A drew 15 A and "Charge 75"
  4.6 A instead of 5.4 A, so up to 1.9 A of the fuse was never used. Right
  after a change the set value counts, as before.

Node-RED sensor -> PwMngt: none (new). "Power budget" on PwM shows the
last allocation.
"""

from __future__ import annotations

import itertools
import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, callback

from ..devices import hub_device_info

BUDGET_FACTOR = 0.85
# The battery's lowest level may run up to fuse x 0.95, as in its own
# fuse check (data/battery_charge_level.py, issue #101).
LOWEST_LEVEL_FACTOR = 0.95
# DIFF (issue #116, Claus 2026-11-23): a battery level above the running one
# needs this much more. Without it Rene's night charge (headroom 3.2-3.5 A,
# "Charge 75" needs 3.26 A) went 75 -> 50 -> 75 every 10 minutes for an hour.
STEP_UP_MARGIN_A = 0.5
VOLTAGE = 230.0
MIN_CAR_A = 6
# Issue #196: the battery's level changes at most this often. The house
# load swings a few amps around the limit, and the battery's own grid
# charge power reports later than the phases, so without a hold its level
# flapped 75 <-> 50 every minute. A phase over fuse x 0.95 or a car waiting
# to start lowers it at once.
LEVEL_HOLD = timedelta(minutes=5)
# Issue #216: after that, a lower (or a higher) level must be what every
# allocation gives for this long. With the phases right at the limit it
# changed with every measurement, and each change made the battery check again.
LEVEL_CONFIRM = timedelta(seconds=60)
# A battery wish is good for this long without being renewed -- the
# automatic charge renews it every hour, a manual charge every 30 s.
BATTERY_WISH_FOR = timedelta(minutes=65)

# Issue #212: a power report counts only when it came at least this long
# after the charger's current was changed -- the car needs a moment to
# follow, so an earlier one may still show the old draw.
REPORT_SETTLE = timedelta(seconds=30)

# Issue #27/#220: for this long after the battery's level was set its
# measured power may not show it yet, and the commanded power counts.
CHARGE_SETTLE = timedelta(seconds=60)
# Issue #220: a measured draw counts as at least this share of the set one,
# so a short dip (a tapering battery, a car that pauses) isn't given away.
MIN_LEVEL_SHARE = 0.75
MIN_CAR_SHARE = 0.85
# select.py's charge commands ("charge_now_75"); importing them from there
# would be circular.
_CHARGE_NOW_PREFIX = "charge_now_"

STATE_IDLE = "idle"
STATE_BATTERY = "battery"
STATE_CARS = "cars"
STATE_SHARED = "shared"
STATE_CARS_FIRST = "cars_first"
STATES = [STATE_IDLE, STATE_BATTERY, STATE_CARS, STATE_SHARED, STATE_CARS_FIRST]

# --- Phase learning --------------------------------------------------------
# A step of at least this many amps on one charger phase (the others still)
# is a measurement: the house phase that moved by 70-130 % of it, while
# the others moved less than half of it, gets a vote.
LEARN_STEP_A = 4.0
LEARN_STILL_A = 1.0
LEARN_MATCH = (0.7, 1.3)
LEARN_OTHERS_SHARE = 0.5
LEARN_VOTES = 3
# Samples come every 10 s (Charger command's check); a longer gap starts over.
LEARN_MAX_GAP = timedelta(seconds=20)
# The step is between sample k-1 and k; the house is read at k-2 (before
# the meters could show it) and at k+3 (30 s later, settled).
_LEARN_BEFORE = 2
_LEARN_AFTER = 3


def amps_per_phase(power_w: float) -> float:
    """Amps per phase for a power spread over three phases at 230 V."""
    return power_w / 3 / VOLTAGE


def charge_level_pct(battery_command: str | None) -> int:
    """The charge level (%) of a charge_now_* command, 0 for anything else
    (issue #116: the level a step up is measured from)."""
    if not battery_command or not battery_command.startswith(_CHARGE_NOW_PREFIX):
        return 0
    return int(battery_command.removeprefix(_CHARGE_NOW_PREFIX))  # "charge_now_75" -> 75


def level_amps(
    pct: int, max_charge_w: float, current_pct: int, own_w: float, settled: bool
) -> float:
    """Amps per phase a battery charge level needs. Issue #220: the running
    level counts with what it measurably draws once it has settled -- it can
    be well below (or a little above) its share of the max charge power. A
    level above the running one needs STEP_UP_MARGIN_A more (issue #116)."""
    needed = amps_per_phase(max_charge_w * pct / 100)
    if pct > current_pct:
        return needed + STEP_UP_MARGIN_A
    if pct == current_pct and settled:
        return max(amps_per_phase(own_w), needed * MIN_LEVEL_SHARE)
    return needed


def car_draw_share(
    drawn_a: float, set_a: float | None, power_at: datetime | None, set_at: datetime | None
) -> float:
    """Issue #220: the share of its set current a car really draws -- 1
    until the charger has reported its power after the last change."""
    if not set_a or drawn_a <= 0 or set_at is None or report_is_stale(power_at, set_at):
        return 1.0
    return min(max(drawn_a / set_a, MIN_CAR_SHARE), 1.0)


def report_is_stale(power_at: datetime | None, set_at: datetime | None) -> bool:
    """Issue #212: whether the charger's power is from before its current
    was last changed. A Wallbox's cloud can leave the power (and "Paused",
    0 W) standing for an hour while the car charges."""
    if set_at is None:
        return False
    return power_at is None or power_at < set_at + REPORT_SETTLE


def estimated_draw_a(
    set_a: float, loads: tuple[float, ...], battery_w: float, phases: int, house_phase: int | None
) -> float:
    """Issue #212: what a car draws when its charger's power is stale: the
    current the charger is set to, but never more than the phases carry
    besides the battery's grid charge -- so a car that isn't charging yet
    isn't counted with more than what is measured. The phase of a 1-phase
    car that isn't learned yet is taken as the most loaded one."""
    carried = [load - amps_per_phase(battery_w) for load in loads]
    if phases >= 2:
        most = min(carried)
    elif house_phase is not None:
        most = carried[house_phase]
    else:
        most = max(carried)
    return max(min(set_a, most), 0.0)


def phase_name(index: int | None) -> str | None:
    return None if index is None else f"L{index + 1}"


@dataclass
class CarWish:
    """An ordered car charge, as the budget sees it."""

    charger_id: str
    want_a: int  # "Charger max load"
    current_a: float  # what it draws now (0 before it starts)
    phases: int  # 1-3
    house_phase: int | None = None  # learned, for a 1-phase charge
    draw_share: float = 1.0  # see car_draw_share()


@dataclass
class BatteryWish:
    """The battery wants to charge from the grid at one of these levels
    (%, highest first)."""

    levels: tuple[int, ...]
    max_charge_w: float
    own_w: float = 0.0  # what its grid charge draws now
    current_pct: int = 0  # the level running now, 0 = not charging
    settled: bool = False  # own_w shows the running level (CHARGE_SETTLE)

    def amps(self, pct: int) -> float:
        return level_amps(pct, self.max_charge_w, self.current_pct, self.own_w, self.settled)


@dataclass
class Allocation:
    """One allocation of the budget."""

    state: str
    limit_a: float
    headroom_a: tuple[float, float, float]
    cars_a: dict[str, int] = field(default_factory=dict)
    # The house phases each car is counted on (None = all three).
    car_phases: dict[str, tuple[int, ...] | None] = field(default_factory=dict)
    battery_wanted: bool = False
    battery_pct: int | None = None
    # The level the allocation itself would give, when LEVEL_HOLD or
    # LEVEL_CONFIRM kept the running one instead.
    battery_held_from: int | None = None

    def attributes(self) -> dict:
        return {
            "battery_held_from": self.battery_held_from,
            "limit_a": round(self.limit_a, 1),
            "headroom_l1": round(self.headroom_a[0], 1),
            "headroom_l2": round(self.headroom_a[1], 1),
            "headroom_l3": round(self.headroom_a[2], 1),
            "battery_wanted": self.battery_wanted,
            "battery_level": self.battery_pct,
            "cars": {
                cid: {
                    "current_a": amps,
                    "phases": None
                    if self.car_phases.get(cid) is None
                    else [phase_name(p) for p in self.car_phases[cid]],
                }
                for cid, amps in self.cars_a.items()
            },
        }


def _candidates(car: CarWish, loads: tuple[float, ...], own_battery_a: float) -> list[int | None]:
    """The house phases a car may be on (None = all three)."""
    if car.phases >= 2:
        return [None]
    if car.house_phase is not None:
        return [car.house_phase]
    # A charging car can only be on a phase that carries at least most of
    # its current.
    plausible = [
        i for i in range(3) if car.current_a < 1 or loads[i] - own_battery_a >= car.current_a * 0.7
    ]
    return plausible or [0, 1, 2]


def _phases_of(choice: int | None) -> tuple[int, ...]:
    return (0, 1, 2) if choice is None else (choice,)


def _allocate_one(
    limit: float,
    lowest_limit: float,
    loads: tuple[float, ...],
    battery: BatteryWish | None,
    cars: list[CarWish],
    choice: tuple[int | None, ...],
) -> tuple[dict[str, int], int | None, bool]:
    """One allocation for one placement of the cars on the house phases:
    the cars' amps, the battery's level (None = pause) and whether the
    battery had to give way."""
    own_battery_a = amps_per_phase(max(battery.own_w, 0.0)) if battery else 0.0
    base = [loads[i] - own_battery_a for i in range(3)]
    for car, chosen in zip(cars, choice):
        for i in _phases_of(chosen):
            base[i] -= car.current_a

    def place(reserve: float) -> tuple[dict[str, int], list[float], bool]:
        room = [limit - base[i] - reserve for i in range(3)]
        amps: dict[str, int] = {}
        fits = True
        for car, chosen in zip(cars, choice):
            phases = _phases_of(chosen)
            given = min(car.want_a, math.floor(min(room[i] for i in phases)))
            if given < MIN_CAR_A:
                fits = False
                given = max(given, 0)
            amps[car.charger_id] = given
            for i in phases:
                room[i] -= given * car.draw_share
        return amps, [r + reserve for r in room], fits

    if battery is None:
        amps, _, _ = place(0.0)
        return amps, None, False

    reserve = battery.amps(battery.levels[-1])
    amps, room, fits = place(reserve)
    gave_way = False
    if cars and not fits:
        amps, room, _ = place(0.0)
        gave_way = True
    if gave_way:
        return amps, None, True
    free = min(room)
    level = next((pct for pct in battery.levels if battery.amps(pct) <= free), None)
    if level is None:
        free_lowest = free + (lowest_limit - limit)
        if battery.amps(battery.levels[-1]) <= free_lowest:
            level = battery.levels[-1]
    return amps, level, False


def allocate(
    fuse_a: float | None,
    loads: tuple[float | None, float | None, float | None],
    battery: BatteryWish | None,
    cars: list[CarWish],
) -> Allocation | None:
    """The budget right now -- None without a fuse size or with a phase
    that can't be read (the battery's own fuse check blocks then, and the
    cars follow the fast fuse cut)."""
    if not fuse_a or any(load is None for load in loads):
        return None
    limit = fuse_a * BUDGET_FACTOR
    lowest_limit = fuse_a * LOWEST_LEVEL_FACTOR
    measured = tuple(float(load) for load in loads)
    own_battery_a = amps_per_phase(max(battery.own_w, 0.0)) if battery else 0.0
    choices = [_candidates(car, measured, own_battery_a) for car in cars]

    best_cars: dict[str, int] = {}
    best_phases: dict[str, tuple[int, ...] | None] = {}
    battery_pct: int | None = None
    gave_way = False
    first = True
    for choice in itertools.product(*choices):
        amps, level, way = _allocate_one(limit, lowest_limit, measured, battery, cars, choice)
        for car, chosen in zip(cars, choice):
            if car.charger_id not in best_cars or amps[car.charger_id] > best_cars[car.charger_id]:
                best_cars[car.charger_id] = amps[car.charger_id]
                best_phases[car.charger_id] = None if chosen is None else (chosen,)
        # The battery gets the worst of the placements.
        if first:
            battery_pct, gave_way = level, way
            first = False
        elif battery_pct is not None and (level is None or level < battery_pct):
            battery_pct, gave_way = level, way

    headroom = tuple(limit - measured[i] for i in range(3))
    if battery is not None and cars:
        state = STATE_CARS_FIRST if battery_pct is None else STATE_SHARED
    elif battery is not None:
        state = STATE_BATTERY
    elif cars:
        state = STATE_CARS
    else:
        state = STATE_IDLE
    return Allocation(
        state=state,
        limit_a=limit,
        headroom_a=headroom,
        cars_a=best_cars,
        car_phases=best_phases,
        battery_wanted=battery is not None,
        battery_pct=battery_pct,
    )


# ---------------------------------------------------------------------------
# Phase learning.
# ---------------------------------------------------------------------------


class HousePhaseLearner:
    """Learns which house phase (L1-L3) each of a charger's phases (P1-P3)
    is wired to, from steps in the charger's current and the main fuse's
    phase loads (Claus 2026-12-17). A 3-phase charge loads all phases
    alike, so it is the 1-phase charges that teach it."""

    def __init__(self) -> None:
        self.house_phase: dict[int, int] = {}
        self._candidate: tuple[int, int] | None = None
        self._votes = 0
        self._samples: deque[tuple[datetime, tuple[float, ...], tuple[float, ...]]] = deque(
            maxlen=_LEARN_BEFORE + _LEARN_AFTER + 1
        )

    def as_dict(self) -> dict:
        return {
            "house_phase": {str(cp): hp for cp, hp in self.house_phase.items()},
            "candidate": list(self._candidate) if self._candidate else None,
            "votes": self._votes,
        }

    def restore(self, data: dict | None) -> None:
        if not isinstance(data, dict):
            return
        try:
            self.house_phase = {int(cp): int(hp) for cp, hp in (data.get("house_phase") or {}).items()}
            candidate = data.get("candidate")
            self._candidate = (int(candidate[0]), int(candidate[1])) if candidate else None
            self._votes = int(data.get("votes") or 0)
        except (TypeError, ValueError, IndexError):
            self.house_phase, self._candidate, self._votes = {}, None, 0

    def for_charge(self, charger_currents: tuple[float, ...] | None) -> int | None:
        """The house phase of a 1-phase charge -- on the charger phase that
        carries current, or P1 before it starts."""
        charger_phase = 0
        if charger_currents and max(charger_currents) >= 1:
            charger_phase = max(range(len(charger_currents)), key=lambda i: charger_currents[i])
        return self.house_phase.get(charger_phase)

    def add(
        self, now: datetime, charger_currents: tuple[float, ...] | None, loads: tuple[float | None, ...]
    ) -> str | None:
        """One sample. Returns a message when a phase was learned."""
        if charger_currents is None or any(load is None for load in loads):
            self._samples.clear()
            return None
        if self._samples and now - self._samples[-1][0] > LEARN_MAX_GAP:
            self._samples.clear()
        self._samples.append((now, tuple(charger_currents), tuple(float(x) for x in loads)))
        if len(self._samples) < self._samples.maxlen:
            return None
        samples = list(self._samples)
        k = _LEARN_BEFORE
        before, prev, at, after = samples[0], samples[k - 1], samples[k], samples[-1]
        currents_after = [s[1] for s in samples[k:]]
        currents_before = [s[1] for s in samples[: k]]
        if any(max(c[i] for c in currents_after) - min(c[i] for c in currents_after) >= LEARN_STILL_A for i in range(3)):
            return None
        if any(max(c[i] for c in currents_before) - min(c[i] for c in currents_before) >= LEARN_STILL_A for i in range(3)):
            return None
        steps = [at[1][i] - prev[1][i] for i in range(3)]
        moved = [i for i in range(3) if abs(steps[i]) >= LEARN_STEP_A]
        if len(moved) != 1 or any(abs(steps[i]) >= LEARN_STILL_A for i in range(3) if i not in moved):
            return None
        charger_phase = moved[0]
        step = steps[charger_phase]
        delta = [after[2][i] - before[2][i] for i in range(3)]
        matches = [i for i in range(3) if LEARN_MATCH[0] <= delta[i] / step <= LEARN_MATCH[1]]
        if len(matches) != 1:
            return None
        house_phase = matches[0]
        if any(abs(delta[i]) >= abs(step) * LEARN_OTHERS_SHARE for i in range(3) if i != house_phase):
            return None
        return self._vote(charger_phase, house_phase)

    def _vote(self, charger_phase: int, house_phase: int) -> str | None:
        if self._candidate == (charger_phase, house_phase):
            self._votes += 1
        else:
            self._candidate = (charger_phase, house_phase)
            self._votes = 1
        if self._votes < LEARN_VOTES or self.house_phase.get(charger_phase) == house_phase:
            return None
        self.house_phase[charger_phase] = house_phase
        return f"charger phase P{charger_phase + 1} is on house phase L{house_phase + 1}"


# ---------------------------------------------------------------------------
# The shared budget between the battery and the chargers.
# ---------------------------------------------------------------------------


class PowerBudget:
    """What the battery and the chargers last told the budget, and the last
    allocation -- one per config entry (get_budget())."""

    def __init__(self) -> None:
        self.active = False
        self._battery: BatteryWish | None = None
        self._battery_until: datetime | None = None
        self.cars: list[CarWish] = []
        self.last: Allocation | None = None
        self._listeners: list[Callable[[], None]] = []
        # The battery's running level and when it last changed (LEVEL_HOLD).
        self._level = 0
        self._level_since: datetime | None = None
        # Since when every allocation gave a lower (True) or a higher
        # (False) level than the running one (LEVEL_CONFIRM).
        self._change_lowers: bool | None = None
        self._change_since: datetime | None = None
        # Issue #198: night (the date it ends) -> hour -> how much of a
        # normal charge hour the cars leave the battery.
        self._car_shares: dict[str, dict[int, float]] = {}

    def car_shares(self, night: str) -> dict[int, float]:
        return self._car_shares.get(night, {})

    def set_car_shares(self, shares: dict[str, dict[int, float]]) -> None:
        self._car_shares = shares

    def set_battery(self, wish: BatteryWish | None, now: datetime) -> None:
        self._battery = wish
        self._battery_until = now + BATTERY_WISH_FOR if wish is not None else None
        level = wish.current_pct if wish is not None else 0
        if level != self._level:
            self._level = level
            self._level_since = now
            self._note_change(None, now)

    def refresh_battery(self, measured_w: float, pct: int, settled: bool, now: datetime) -> None:
        """Issue #220: what the battery draws right now. It only tells its
        wish when it runs its own check, which can be an hour apart, while
        the cars allocate every 10 s."""
        wish = self.battery(now)
        if wish is None:
            return
        own_w = max(measured_w, 0.0) if pct else 0.0
        if pct and not settled:
            own_w = max(own_w, wish.max_charge_w * pct / 100)
        until = self._battery_until
        self.set_battery(replace(wish, own_w=own_w, current_pct=pct, settled=settled), now)
        self._battery_until = until

    def _note_change(self, lowers: bool | None, now: datetime) -> None:
        """Remember since when the allocations agree on a direction (None =
        they give the running level)."""
        if lowers != self._change_lowers:
            self._change_lowers = lowers
            self._change_since = now if lowers is not None else None

    def _hold_level(
        self,
        allocation: Allocation,
        fuse_a: float,
        loads: tuple[float, ...],
        now: datetime,
    ) -> Allocation:
        """Keep the battery's running level for a while after it changed
        (LEVEL_HOLD) and until a change has been asked for long enough
        (LEVEL_CONFIRM) -- not when a phase is over fuse x 0.95 (the
        battery's lowest level is allowed up to there, so it is a real
        overload) or a car waits to start (the cars come first)."""
        running = self._level
        wanted = allocation.battery_pct
        if running <= 0 or self.battery(now) is None or wanted == running:
            self._note_change(None, now)
            return allocation
        lowering = wanted is None or wanted < running
        self._note_change(lowering, now)
        held = self._level_since is not None and now - self._level_since < LEVEL_HOLD
        confirmed = self._change_since is not None and now - self._change_since >= LEVEL_CONFIRM
        if confirmed and not held:
            return allocation
        if lowering and (
            any(load > fuse_a * LOWEST_LEVEL_FACTOR for load in loads)
            or any(car.current_a < MIN_CAR_A for car in self.cars)
        ):
            return allocation
        allocation.battery_pct = running
        allocation.battery_held_from = wanted
        if allocation.state == STATE_CARS_FIRST:
            allocation.state = STATE_SHARED
        return allocation

    def battery(self, now: datetime) -> BatteryWish | None:
        if self._battery_until is None or now >= self._battery_until:
            return None
        return self._battery

    def allocate(
        self, fuse_a: float | None, loads: tuple[float | None, float | None, float | None], now: datetime
    ) -> Allocation | None:
        """Allocate with what the battery and the chargers last wanted, and
        tell the sensor."""
        self.last = allocate(fuse_a, loads, self.battery(now), self.cars) if self.active else None
        if self.last is not None and fuse_a:
            self.last = self._hold_level(self.last, fuse_a, tuple(float(load) for load in loads), now)
        else:
            self._note_change(None, now)
        for listener in list(self._listeners):
            listener()
        return self.last

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove


_BUDGETS: dict[str, PowerBudget] = {}


def get_budget(entry_id: str) -> PowerBudget:
    if entry_id not in _BUDGETS:
        _BUDGETS[entry_id] = PowerBudget()
    return _BUDGETS[entry_id]


def signal_car_hours(entry_id: str) -> str:
    """Issue #198: sent when the hours the cars leave the battery changed."""
    return f"pwmngt_car_hours_{entry_id}"


def signal_power_budget(entry_id: str) -> str:
    """Sent when the battery's share changes -- the battery checks again."""
    return f"pwmngt_power_budget_{entry_id}"


class PwMngtPowerBudgetSensor(SensorEntity):
    """"Power budget" on PwM: the last allocation (diagnostic)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "power_budget"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:scale-balance"

    def __init__(self, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_power_budget"
        self._attr_device_info = hub_device_info(entry)
        self._budget = get_budget(entry.entry_id)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._budget.async_listen(self._handle_update))
        self._handle_update()

    @callback
    def _handle_update(self) -> None:
        last = self._budget.last
        if last is None:
            self._attr_native_value = STATE_IDLE
            self._attr_extra_state_attributes = {"active": self._budget.active}
        else:
            self._attr_native_value = last.state
            self._attr_extra_state_attributes = {"active": True, **last.attributes()}
        if self.hass is not None:
            self.async_write_ha_state()
