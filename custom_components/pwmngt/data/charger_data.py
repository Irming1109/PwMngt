"""Charger data: each charger's state, power, current, km charged and
remaining, plus the phases the car charges on (issue #192).

Port of Claus's Node-RED function "Ladebokse Tilstande og data" (tab
"Ladebokse", run every 10 s by the inject "Opdater 10. sek"), from Claus's
export dated 28-10-2026 -- Claus's version is the reference.

    Node-RED sensor                     PwMngt (PwM Charger1/2)
    select.ladeboks_1_tilstand          sensor state
    sensor.ladeboks_1_effekt            sensor power
    sensor.ladeboks_1_ampere            sensor current
    sensor.ladeboks_1_km                sensor km_charged
    sensor.ladeboks_1_mangler           sensor remaining
    number.ladeboks_1_antal_faser       sensor charging_phases (measured)

Differences from Node-RED (#40):
- The charger's entities are found on its device on (platform,
  translation_key) (CHARGER_ENTITY_TRANSLATION_KEYS), not from a serial
  number or a hardcoded Wallbox entity_id.
- "Auto fra bil" (km per kWh from the car) never worked -- it read its own
  select again and ended at 5 km/kWh -- and is left out until a car
  integration can supply it.
- "Remaining" is the daily charge limit minus the km charged this session.
  Node-RED's top-up ("efterfyld") and charge period also cleared it --
  that comes with the daily charge in issue #194.
- A charge is "Active - manual" while the charger command (#194) charges
  an order or a charge started outside PwMngt, else "Active - solar";
  Node-RED told them apart by its "PV ladning aktiv" select. Node-RED's
  "Pause with >= 100 W is a manual charge" is left out: it read "Active -
  manual" for a moment whenever a charge started or stopped (status and
  power update apart), which locked the house battery (#192, #194).
- Node-RED's "Ready"/"awaiting_start" also looked at its own command
  ("Start", "Faseskift"), which PwMngt doesn't have yet (#193).
- A car just plugged in starts at 0 km: the last session's energy, which an
  Easee keeps showing until the new session reports its own, isn't
  counted again (session_kwh(), #192). Node-RED showed the last car's km.
- Km charged follows the charge between the charger's own energy reports:
  an Easee sends its session energy in steps of about 1 kWh (6 km), so an
  order for 20 km could run up to a step too long. The measured power is
  added since the last report, and each report sets the count again; it
  never goes down while the car is plugged in (SessionEnergy, Claus
  2026-12-17). An Easee that starts its count over with the car still
  plugged in -- Enkel Energi's pauses -- adds up (Claus 2026-12-20), also
  when it never reports the 0 (LifetimeFloor, Claus 2027-01-02).
  Only for an Easee: a Wallbox reports in steps of 0.01 kWh, but its power
  minutes late, so it uses the Wallbox's own energy (charged_kwh()).

New -- the phases a car charges on, measured per session, since cars move
between chargers and charge on 1, 2 or 3 phases (#192): from the current
per phase when the charger has it (Easee's "current" sensor), else from
power / (230 V x the charger's current), counted only while the car draws
80-110 % of a whole number of phases -- a car slowing down near full must
not look like a 1-phase car. A reading counts once it has held for a
minute; the session's highest is the car's ceiling, kept until the car is
unplugged.

New -- what a session has cost (SessionCost, Claus 2026-12-23): the
electricity bought for the car at the price in force while it charged, and
(issue #200, Claus 2026-12-29) what the house battery gave it of grid energy
at what that energy cost on average -- savings_data's pool price, so the
battery's losses aren't in it. Sun counts as 0, also from the battery. The
EV card shows it once the car no longer charges.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import (
    CAR_DAILY_FULL,
    CAR_DAILY_NONE,
    CHARGER_MAX_CURRENT_A,
    CHARGER_ROLE_ENABLED,
    CHARGER_ROLE_LIFETIME_ENERGY,
    CHARGER_ROLE_PHASE_CURRENT,
    CHARGER_ROLE_POWER,
    CHARGER_ROLE_SESSION_ENERGY,
    CHARGER_ROLE_SET_CURRENT,
    CHARGER_ROLE_STATUS,
    CHARGER_TYPE_EASEE,
    CHARGER_TYPE_NOT_INSTALLED,
    EASEE_PHASE_CURRENT_ATTRIBUTES,
)
from ..devices import charger_device_info
from ..helpers.state_helper import read_float_state
from ..properties import charger_properties, hub_properties, pv_properties
from ..properties.car_properties import DEFAULT_KM_PER_KWH
from .car_data import get_car_sessions

# Node-RED's inject "Opdater 10. sek".
UPDATE_INTERVAL = timedelta(seconds=10)
# SessionEnergy: the power is added for at most this long between two
# reads (a missed update), and at most this far ahead of the charger's own
# session energy -- an Easee reports about every 1 kWh.
MAX_ADD_GAP = timedelta(minutes=1)
MAX_ADDED_KWH = 2.0
# A new count climbs in steps of about 1 kWh, so a rise above this back to
# what was reported before a fall (at most as much over it, for the last
# kWh the charger kept to itself) is the old count again.
REPORT_STEP_KWH = 1.5
# The Easee integration reports 0 for a moment before the real value after a
# reload or a restart: a session energy that falls within this long of the
# charger's return is not taken as a new count.
REPORT_SETTLE = timedelta(seconds=30)
# Node-RED holds the last state for 18 runs of a Wallbox "Disconnected"
# (a short drop-out of its cloud), i.e. 18 x 10 s.
DISCONNECTED_HOLD = timedelta(seconds=180)

# SessionCost: a session first seen with more than this has charged before
# its cost was counted.
COST_START_MAX_KWH = 0.1
# The cost is only known when (nearly) all of the session's energy is booked.
COST_MIN_BOOKED = 0.95

STATE_NO_CAR = "No car connected"
STATE_INACTIVE = "Inactive"
STATE_PAUSED = "Paused"
STATE_ACTIVE_SOLAR = "Active - solar"
STATE_ACTIVE_MANUAL = "Active - manual"
STATE_NO_DEMAND = "No demand"
STATE_UNKNOWN = "Unknown"
STATES = [
    STATE_NO_CAR,
    STATE_INACTIVE,
    STATE_PAUSED,
    STATE_ACTIVE_SOLAR,
    STATE_ACTIVE_MANUAL,
    STATE_NO_DEMAND,
    STATE_UNKNOWN,
]

# Daily charge limit "Full" in km (Node-RED: mangler = 1000).
DAILY_FULL_KM = 1000

VOLTAGE = 230.0
# A phase carrying at least this much (A) is charging.
PHASE_ACTIVE_MIN_A = 2.0
# Power-based reading: the car must draw 80-110 % of n phases x the
# charger's current to count as n phases.
PHASE_RATIO_MIN = 0.8
PHASE_RATIO_MAX = 1.1
# A charger drawing at least this much (W) is charging -- the same limit
# as the battery lock (charger_properties.CAR_CHARGING_MIN_W).
CHARGING_MIN_W = charger_properties.CAR_CHARGING_MIN_W
# How long a phase reading must hold before it counts.
PHASE_STABLE_FOR = timedelta(minutes=1)

PHASE_SOURCE_CURRENT = "phase_current"
PHASE_SOURCE_POWER = "power"

# Status strings Node-RED's mapStatusToState() knows, Easee and Wallbox.
_STATUS_HOLD = "Disconnected"
_STATUS_NO_CAR = ("disconnected", "Ready", "Locked")
# Easee with another operator (Enkel Energi, issue #202): a car is plugged in
# and waits for the operator to start -- unknown to Node-RED.
_STATUS_INACTIVE = ("Locked, car connected", "awaiting_authorization", "de_authorizing")
_STATUS_PAUSED = ("Paused",)
_STATUS_CHARGING = ("charging", "Charging")
_STATUS_NO_DEMAND = ("completed", "Waiting for car demand")
_STATUS_AWAITING = ("awaiting_start", "ready to charge", "Ready to charge", "ready_to_charge")
# A charger whose session energy is 0 in these states (Node-RED's
# "forbrug"): Easee "disconnected", Wallbox "Locked, car connected",
# "Ready" and "Locked".
_STATUS_NO_SESSION = ("disconnected", "Locked, car connected", "Ready", "Locked")
# The charger can't be read; Easee says "unknown 0" just after a reload.
_STATUS_UNREADABLE = ("unknown", "unavailable")


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


def map_status(
    status: str | None,
    enabled: str | None,
    power_w: float | None,
    previous: str | None,
    held_for: timedelta | None,
    manual: bool = False,
) -> str:
    """The charger's state from its own status -- Node-RED's
    mapStatusToState(); manual: the charger command charges an order or an
    outside charge (issue #194).

    held_for: how long the status has been Wallbox's "Disconnected" (a
    cloud drop-out), during which the previous state is kept."""
    if status == _STATUS_HOLD:
        if previous is not None and held_for is not None and held_for < DISCONNECTED_HOLD:
            return previous
        return STATE_UNKNOWN
    if status in _STATUS_NO_CAR:
        state = STATE_NO_CAR
    elif status in _STATUS_INACTIVE:
        state = STATE_INACTIVE
    elif status in _STATUS_PAUSED:
        state = STATE_PAUSED
    elif status in _STATUS_CHARGING:
        state = STATE_ACTIVE_MANUAL if manual else STATE_ACTIVE_SOLAR
    elif status in _STATUS_NO_DEMAND:
        state = STATE_NO_DEMAND
    elif status in _STATUS_AWAITING:
        state = STATE_PAUSED if enabled == "on" else STATE_INACTIVE
    else:
        state = STATE_UNKNOWN
    return state


def session_kwh(
    status: str | None, energy_kwh: float | None, ended_kwh: float | None = None
) -> float | None:
    """The energy this charging session has added (Node-RED's "forbrug") --
    0 while the charger shows no session.

    ended_kwh: the session energy the charger showed when the last session
    ended. An Easee keeps it until a new session reports its own (and even
    sends the last session's total as the car leaves), so a car just
    plugged in showed the last car's "1 km charged" -- in Node-RED too
    (Claus 2026-12-16). While the energy is still that value, it is 0."""
    if status in _STATUS_NO_SESSION:
        return 0.0
    if ended_kwh is not None and energy_kwh == ended_kwh:
        return 0.0
    return energy_kwh


def _float_pair(value) -> tuple[float, float] | None:
    """SessionEnergy.before_fall or LifetimeFloor.anchor from the restored
    attribute."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    first, second = _float(value[0]), _float(value[1])
    return None if first is None or second is None else (first, second)


class SessionEnergy:
    """The energy charged since the car was plugged in, from the charger's
    own reports.

    reported_kwh (session_kwh()) is the truth, but an Easee sends it in
    steps of about 1 kWh; between them the measured power is added (power
    x time -- the power last read holds until the next, as an Easee only
    sends it when it changes). A new report sets the estimate to it again.
    The estimate never goes down while the car is plugged in: a report
    below it (the power added a bit too much) is held until the report
    catches up. At most MAX_ADDED_KWH ahead of the report, should the
    reports stop coming.

    An Easee run by another operator (Enkel Energi, issue #202) starts its
    count over after every pause, with the car still plugged in: a night of
    7.3 kWh in ten pieces showed only the last 0.4 (Claus 2026-12-20). So a
    report that falls adds what was charged before it (earlier_kwh). Only
    the car leaving starts over -- always, also when the charger reported 0
    all along and only the estimate had counted (Rene 2026-12-20).

    But the fall can be a false one: an Easee reported 0 at the end of
    Enkel's night and the same 45.9 kWh again after a restart, so the night
    was counted twice (Claus 2026-12-21). When the report comes back to
    what it was before the fall, the fall is undone (_same_count()).

    The estimate survives a restart (restore()): an Easee doesn't send the
    session's last kWh while the car stays plugged in, so a charge that
    stopped between two reports would otherwise fall back to the last
    report -- 26 km became 20 (Claus 2026-12-17)."""

    def __init__(self) -> None:
        self._away = False
        self._back_at: datetime | None = None
        self._reset()

    def _reset(self) -> None:
        self.reported_kwh: float | None = None
        self.earlier_kwh = 0.0
        # The report before it last fell, and earlier_kwh at that time.
        self.before_fall: tuple[float, float] | None = None
        self.added_kwh = 0.0
        self.shown_kwh: float | None = None
        self._power_w: float | None = None
        self._at: datetime | None = None

    def restore(
        self,
        reported_kwh: float | None,
        shown_kwh: float | None,
        earlier_kwh: float | None,
        before_fall: tuple[float, float] | None = None,
    ) -> None:
        """Go on from before a restart. Replaces what an update before it may
        have read; has the car left since, the next update starts over."""
        if reported_kwh is None or shown_kwh is None or shown_kwh < reported_kwh:
            return
        self._reset()
        self.reported_kwh = reported_kwh
        self.earlier_kwh = earlier_kwh or 0.0
        self.added_kwh = min(MAX_ADDED_KWH, max(0.0, shown_kwh - reported_kwh - self.earlier_kwh))
        self.shown_kwh = shown_kwh
        self.before_fall = before_fall
        self._away = True

    def _same_count(self, reported_kwh: float) -> bool:
        """The report is back at the count it fell from."""
        if self.before_fall is None:
            return False
        over = reported_kwh - self.before_fall[0]
        return over == 0 or (
            0 < over <= REPORT_STEP_KWH and reported_kwh - (self.reported_kwh or 0.0) > REPORT_STEP_KWH
        )

    def update(
        self, reported_kwh: float | None, power_w: float | None, now: datetime, connected: bool
    ) -> float | None:
        """The energy charged now (kWh), or None while the charger can't be
        read. connected: False when the charger says no car is plugged in."""
        if reported_kwh is None:
            # A drop-out: nothing is added meanwhile, the count is kept.
            self._away = True
            self._power_w = None
            self._at = None
            return None
        if self._away:
            self._away = False
            self._back_at = now
        if not connected:
            self._reset()
            self.reported_kwh = reported_kwh
            self.shown_kwh = reported_kwh
            return self.shown_kwh
        if self.reported_kwh is None:
            self.shown_kwh = reported_kwh
        elif reported_kwh < self.reported_kwh:
            if self._back_at is not None and now - self._back_at < REPORT_SETTLE:
                return self.shown_kwh
            self.before_fall = (self.reported_kwh, self.earlier_kwh)
            self.earlier_kwh = self.shown_kwh or 0.0
            self.added_kwh = 0.0
        elif reported_kwh != self.reported_kwh:
            if self._same_count(reported_kwh):
                self.earlier_kwh = self.before_fall[1]
                self.before_fall = None
            self.added_kwh = 0.0
        elif self._at is not None and self._power_w:
            seconds = min((now - self._at).total_seconds(), MAX_ADD_GAP.total_seconds())
            if seconds > 0:
                self.added_kwh = min(MAX_ADDED_KWH, self.added_kwh + self._power_w * seconds / 3_600_000)
        self.reported_kwh = reported_kwh
        self._power_w = power_w if power_w and power_w > 0 else None
        self._at = now
        self.shown_kwh = max(self.shown_kwh or 0.0, self.earlier_kwh + reported_kwh + self.added_kwh)
        return self.shown_kwh

    def raise_to(self, kwh: float) -> None:
        """At least kwh has been charged (LifetimeFloor). Only what is shown:
        the charger's next reports count on as before and take over once
        they are past it."""
        if self.shown_kwh is not None:
            self.shown_kwh = max(self.shown_kwh, kwh)


class LifetimeFloor:
    """The least the car plugged in has charged, from the charger's lifetime
    counter (issue #202).

    An Easee run by Enkel Energi starts its session count over after every
    pause, but doesn't always report the 0: on 2027-01-01 it went from 0.534
    straight to 1.090, a new count that looked like the old one going on, and
    0.5 kWh was lost. The lifetime counter never starts over.

    An Easee sends it about once an hour, minutes late, with the value at the
    last full hour. So it can't follow a charge, only say that at least so
    much was charged. It counts from an anchor (the counter and what was
    shown then), taken in a pause: the charger must not have charged since
    that full hour, or the shown energy is ahead of the counter. A charge
    without pauses therefore never gets one. Kept until the car leaves."""

    def __init__(self) -> None:
        # (the lifetime counter, the energy shown) -- both kWh.
        self.anchor: tuple[float, float] | None = None
        self._last_kwh: float | None = None
        self._charged_at: datetime | None = None
        self._watched_since: datetime | None = None

    def update(
        self,
        lifetime_kwh: float | None,
        shown_kwh: float | None,
        power_w: float | None,
        now: datetime,
        connected: bool,
    ) -> float | None:
        """The least energy (kWh) charged, or None when it can't be told."""
        if power_w is None:
            # Not seen: it may have charged meanwhile.
            self._watched_since = None
        else:
            self._watched_since = self._watched_since or now
            if power_w >= CHARGING_MIN_W:
                self._charged_at = now
        if not connected:
            self.anchor = None
        if lifetime_kwh is None:
            return None
        reported = self._last_kwh is not None and lifetime_kwh != self._last_kwh
        self._last_kwh = lifetime_kwh
        if not connected or shown_kwh is None:
            return None
        if self.anchor is not None:
            return self.anchor[1] + (lifetime_kwh - self.anchor[0])
        full_hour = now.replace(minute=0, second=0, microsecond=0)
        if (
            reported
            and self._watched_since is not None
            and self._watched_since <= full_hour
            and (self._charged_at is None or self._charged_at < full_hour)
        ):
            self.anchor = (lifetime_kwh, shown_kwh)
        return None


def grid_share(
    car_w: float | None, grid_w: float | None, battery_w: float | None, pv_w: float | None
) -> float | None:
    """How much of the car's power is bought (0-1), or None when it can't be
    told. The same split as the EV card's ring (_carSources() in
    www/pwm-cards.js): the car gets what sun and battery leave after the
    house, and a charging battery takes the sun before the grid. grid_w > 0
    is buying, battery_w > 0 discharging."""
    if not car_w or car_w < CHARGING_MIN_W or None in (grid_w, battery_w, pv_w):
        return None
    grid_to_battery = max(0.0, max(-battery_w, 0.0) - max(pv_w, 0.0))
    return min(1.0, max(0.0, grid_w - grid_to_battery) / car_w)


def battery_share(
    car_w: float | None, grid_w: float | None, battery_w: float | None, pv_w: float | None
) -> float | None:
    """Issue #200: how much of the car's power the house battery gives (0-1),
    by grid_share()'s split: the house takes the sun first, then the battery,
    and the car what is left of both. None when grid_share() is."""
    bought = grid_share(car_w, grid_w, battery_w, pv_w)
    if bought is None:
        return None
    house_w = max(0.0, pv_w + grid_w + battery_w - car_w)
    house_from_battery_w = max(0.0, house_w - max(pv_w, 0.0))
    return min(1.0 - bought, max(0.0, battery_w - house_from_battery_w) / car_w)


@dataclass
class BatteryMix:
    """Issue #200: how much of what the battery gives now is grid energy
    (0-1), as battery_data's ledger books it: from its running totals of
    points discharged, and until they move, from what the battery holds."""

    share: float | None = None
    _grid: float | None = None
    _total: float | None = None

    def update(
        self, grid_out: float | None, total_out: float | None, soc_grid: float | None, soc_pv: float | None
    ) -> float:
        if grid_out is not None and total_out is not None:
            # A fall is the ledger starting over with an empty battery.
            if self._total is not None and total_out > self._total and grid_out >= self._grid:
                self.share = min(1.0, (grid_out - self._grid) / (total_out - self._total))
            self._grid, self._total = grid_out, total_out
        if self.share is not None:
            return self.share
        held = (soc_grid or 0.0) + (soc_pv or 0.0)
        return (soc_grid or 0.0) / held if held > 0 else 0.0


@dataclass
class SessionCost:
    """What the session has cost (kr): every rise in its energy x the part
    of the car's power that is bought x the price now, plus the battery's
    part x what its energy cost (issue #200). A rise that can't be priced
    yet waits until it can."""

    kr: float = 0.0
    booked_kwh: float = 0.0
    # False: the car had charged before the cost was counted.
    known: bool = True
    _share: float | None = None
    _battery_share: float = 0.0

    def update(
        self,
        kwh: float | None,
        share: float | None,
        price: float | None,
        battery: float | None = None,
        battery_price: float = 0.0,
    ) -> None:
        """battery: battery_share(); battery_price: what a kWh of it cost."""
        if share is not None:
            self._share = share
            self._battery_share = battery or 0.0
        if kwh is None or not self.known:
            return
        if kwh > self.booked_kwh and self._share is not None and price is not None:
            per_kwh = self._share * price + self._battery_share * battery_price
            self.kr += (kwh - self.booked_kwh) * per_kwh
            self.booked_kwh = kwh

    def total(self, kwh: float | None) -> float | None:
        """The cost of the session's kwh, or None when it isn't known."""
        if not self.known or not kwh or not COST_MIN_BOOKED <= self.booked_kwh / kwh <= 1 / COST_MIN_BOOKED:
            return None
        return round(self.kr, 2)


def charged_kwh(
    charger_type: str | None,
    session_energy: SessionEnergy,
    reported_kwh: float | None,
    power_w: float | None,
    now: datetime,
    connected: bool,
) -> float | None:
    """The session energy to show: estimated between an Easee's coarse
    reports, else the charger's own. A Wallbox kept reporting 10.4 kW for
    1.5 minutes after the car had stopped, so the estimate showed 0.42 kWh
    where 0.23 was charged (Kasper's 2026-12-18)."""
    if charger_type != CHARGER_TYPE_EASEE:
        return reported_kwh
    return session_energy.update(reported_kwh, power_w, now, connected)


def km_charged(energy_kwh: float | None, km_per_kwh: float | None) -> int | None:
    """km charged this session: energy x km per kWh."""
    if energy_kwh is None or km_per_kwh is None:
        return None
    return round(energy_kwh * km_per_kwh)


def remaining_km(daily_limit: str | None, km: int | None) -> int:
    """km left to the daily charge limit (Node-RED's "mangler"): 0 for
    "none", DAILY_FULL_KM for "full", else the limit minus km, never below
    0."""
    if daily_limit in (None, CAR_DAILY_NONE):
        return 0
    if daily_limit == CAR_DAILY_FULL:
        return DAILY_FULL_KM
    try:
        limit = float(daily_limit)
    except ValueError:
        return 0
    return max(0, round(limit - (km or 0)))


def phases_from_current(phase_currents: list[float]) -> int | None:
    """Phases carrying at least PHASE_ACTIVE_MIN_A, or None for none."""
    count = sum(1 for current in phase_currents if current >= PHASE_ACTIVE_MIN_A)
    return count or None


def phases_from_power(power_w: float | None, set_current_a: float | None) -> int | None:
    """Phases from power / (230 V x the charger's current): n when the car
    draws PHASE_RATIO_MIN-PHASE_RATIO_MAX of n phases, else None (e.g. a
    car slowing down near full)."""
    if power_w is None or not set_current_a or power_w < CHARGING_MIN_W:
        return None
    ratio = power_w / (VOLTAGE * set_current_a)
    for phases in (1, 2, 3):
        if phases * PHASE_RATIO_MIN <= ratio <= phases * PHASE_RATIO_MAX:
            return phases
    return None


@dataclass
class PhaseSession:
    """The phases measured during one car's session at a charger."""

    phases: int | None = None
    car_phases: int | None = None
    source: str | None = None
    candidate: int | None = None
    candidate_since: datetime | None = None

    def update(self, reading: int | None, source: str | None, now: datetime) -> None:
        """Take a new reading: it counts as phases once it has held for
        PHASE_STABLE_FOR; the session's highest is car_phases."""
        if reading is None:
            self.phases = None
            self.candidate = None
            self.candidate_since = None
            return
        if reading != self.candidate:
            self.candidate = reading
            self.candidate_since = now
        if now - self.candidate_since >= PHASE_STABLE_FOR:
            self.phases = reading
            self.source = source
            self.car_phases = max(self.car_phases or 0, reading)


@dataclass(frozen=True)
class LastSession:
    """What the car that left had charged; end: when it last charged; cost
    in kr, None when not known."""

    kwh: float
    km: int
    end: datetime
    cost: float | None = None


@dataclass
class ChargerData:
    """One charger's figures, for its sensors."""

    state: str | None = None
    power_w: float | None = None
    current_a: float | None = None
    # Issue #212: when the power and the set current last changed. Not
    # when they were last reported: the Wallbox integration writes the same
    # old value again on every poll.
    power_at: datetime | None = None
    current_at: datetime | None = None
    km: int | None = None
    remaining: int | None = None
    session_kwh: float | None = None
    # The charger's own session energy (session_kwh is it plus the power
    # since its last report -- SessionEnergy).
    reported_session_kwh: float | None = None
    # The last session's energy, while the charger still reports it
    # (session_kwh()'s ended_kwh).
    ended_kwh: float | None = None
    # Charged before the charger last started its count over, with the same
    # car plugged in (SessionEnergy.earlier_kwh).
    earlier_session_kwh: float = 0.0
    # What it reported before that, should the count come back
    # (SessionEnergy.before_fall).
    before_fall: tuple[float, float] | None = None
    # LifetimeFloor.anchor.
    lifetime_anchor: tuple[float, float] | None = None
    # When the car plugged in last charged.
    session_end: datetime | None = None
    # The last car's charge, kept after it has left: an Enkel night is over
    # and the car gone before anyone looks at the card (Claus 2026-12-20).
    last_session: LastSession | None = None
    # None until the charger has been read (_update_cost()).
    session_cost: SessionCost | None = None
    phase_session: PhaseSession = field(default_factory=PhaseSession)
    # Issue #196: the current on each of the charger's phases (P1-P3) --
    # Easee's own per phase, else the power on the phases it charges on.
    phase_currents: tuple[float, float, float] | None = None


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


class ChargerTracker:
    """Reads one charger every UPDATE_INTERVAL and tells its sensors."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> None:
        self.hass = hass
        self.entry = entry
        self.charger_id = charger_id
        self.data = ChargerData()
        # Set by the charger command (data/charger_command.py, issue #194).
        self.manual = False
        self._listeners: list[Callable[[], None]] = []
        self._hold_since: datetime | None = None
        # The session energy left over from the last session -- see
        # session_kwh(). Kept over a restart (restore_ended_energy()).
        self._ended_kwh: float | None = None
        # Kept over a restart (restore_session_energy()).
        self._session_energy = SessionEnergy()
        self._lifetime_floor = LifetimeFloor()
        self._energy_entity_id: str | None = None
        self._unsub_energy: CALLBACK_TYPE | None = None
        # This session so far, becoming data.last_session as the car leaves.
        self._current_session: LastSession | None = None
        self._battery_mix = BatteryMix()  # issue #200
        self._unsub: CALLBACK_TYPE | None = None

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener after every update; starts the tracker with the
        first listener. Returns the remove callback."""
        self._listeners.append(listener)
        if self._unsub is None:
            self._unsub = async_track_time_interval(self.hass, self._async_update, UPDATE_INTERVAL)
            self.hass.async_create_task(self._async_update())

        @callback
        def _remove() -> None:
            self._listeners.remove(listener)
            if not self._listeners and self._unsub is not None:
                self._unsub()
                self._unsub = None
                self._follow_energy(None)

        return _remove

    @callback
    def set_manual(self, manual: bool) -> None:
        """Called by the charger command after each run. A charge it now
        calls manual (or no longer) reads so at once, not first at the
        next update -- the house battery follows the State."""
        if manual == self.manual:
            return
        self.manual = manual
        state = self.data.state
        if state not in (STATE_ACTIVE_SOLAR, STATE_ACTIVE_MANUAL):
            return
        self.data.state = STATE_ACTIVE_MANUAL if manual else STATE_ACTIVE_SOLAR
        for listener in list(self._listeners):
            listener()

    @callback
    def restore_session_energy(
        self,
        reported_kwh: float | None,
        shown_kwh: float | None,
        earlier_kwh: float | None,
        before_fall: tuple[float, float] | None,
        lifetime_anchor: tuple[float, float] | None,
    ) -> None:
        """km charged from before a restart (SessionEnergy.restore())."""
        self._session_energy.restore(reported_kwh, shown_kwh, earlier_kwh, before_fall)
        self._lifetime_floor.anchor = lifetime_anchor

    @callback
    def restore_ended_energy(self, ended_kwh: float | None) -> None:
        """The last session's energy from before a restart. Without it a car
        plugged in but not charged yet got the last charge as its own, and
        the 4 km stayed on top of the next one (Claus 2027-01-01)."""
        if self._ended_kwh is None:
            self._ended_kwh = ended_kwh

    @callback
    def restore_sessions(self, current: LastSession | None, last: LastSession | None) -> None:
        """The charge of the car plugged in and of the last car, from before
        a restart."""
        if current is not None:
            self._current_session = current
        if self.data.last_session is None:
            self.data.last_session = last

    @callback
    def restore_session_cost(self, kr: float | None, booked_kwh: float | None) -> None:
        """The session's cost from before a restart. Without it (the first
        start with this version) the session's cost is not known, unless it
        hasn't charged."""
        if kr is not None and booked_kwh is not None:
            self.data.session_cost = SessionCost(kr, booked_kwh)

    @callback
    def restore_car_phases(self, car_phases: int | None) -> None:
        """The car's ceiling from before a restart -- kept if the car is
        still plugged in (the next update clears it otherwise)."""
        if car_phases in (1, 2, 3) and self.data.phase_session.car_phases is None:
            self.data.phase_session.car_phases = car_phases

    @callback
    def _follow_energy(self, entity_id: str | None) -> None:
        """Take every report of an Easee's session energy: before a pause it
        sends the session's total and 0 within the same second, and reading
        every UPDATE_INTERVAL missed the total."""
        if entity_id == self._energy_entity_id:
            return
        if self._unsub_energy is not None:
            self._unsub_energy()
            self._unsub_energy = None
        self._energy_entity_id = entity_id
        if entity_id is not None:
            self._unsub_energy = async_track_state_change_event(self.hass, [entity_id], self._handle_energy)

    @callback
    def _handle_energy(self, event: Event) -> None:
        ids = charger_properties.charger_entities(self.hass, self.entry, self.charger_id).entity_ids
        status_state = self.hass.states.get(ids.get(CHARGER_ROLE_STATUS, ""))
        self._update_session(
            CHARGER_TYPE_EASEE,
            status_state.state if status_state is not None else None,
            _energy_kwh(event.data["new_state"]),
            _power_w(self.hass.states.get(ids.get(CHARGER_ROLE_POWER, ""))),
            dt_util.utcnow(),
        )

    def _update_session(
        self,
        charger_type: str | None,
        status: str | None,
        energy: float | None,
        power_w: float | None,
        now: datetime,
    ) -> None:
        """The session's energy from the charger's latest report."""
        data = self.data
        readable = status is not None and not status.startswith(_STATUS_UNREADABLE)
        if energy is not None and readable:
            if status in _STATUS_NO_SESSION:
                self._ended_kwh = energy
            elif energy > 0 and energy != self._ended_kwh:
                # The new session's own energy has arrived. A 0 is not it:
                # an Easee can report 0 and then the last session's again.
                self._ended_kwh = None
        reported = session_kwh(status, energy, self._ended_kwh) if readable else None
        data.reported_session_kwh = reported
        data.ended_kwh = self._ended_kwh
        data.session_kwh = charged_kwh(
            charger_type, self._session_energy, reported, power_w, now, status not in _STATUS_NO_CAR
        )
        data.earlier_session_kwh = self._session_energy.earlier_kwh
        data.before_fall = self._session_energy.before_fall

    def _check_lifetime(
        self, status: str | None, lifetime_kwh: float | None, power_w: float | None, now: datetime
    ) -> None:
        """Issue #202: the session's energy is at least what the charger's
        lifetime counter says (LifetimeFloor)."""
        if status is None or status.startswith(_STATUS_UNREADABLE):
            return
        data = self.data
        floor = self._lifetime_floor.update(
            lifetime_kwh, data.session_kwh, power_w, now, status not in _STATUS_NO_CAR
        )
        data.lifetime_anchor = self._lifetime_floor.anchor
        if floor is not None and data.session_kwh is not None and floor > data.session_kwh:
            self._session_energy.raise_to(floor)
            data.session_kwh = floor

    async def _async_update(self, _now: datetime | None = None) -> None:
        self._update()
        for listener in list(self._listeners):
            listener()

    def _update(self) -> None:
        hass = self.hass
        data = self.data
        charger_type = charger_properties.charger_type(hass, self.entry, self.charger_id)
        if charger_type in (None, CHARGER_TYPE_NOT_INSTALLED):
            self.data = ChargerData()
            return
        entities = charger_properties.charger_entities(hass, self.entry, self.charger_id)
        ids = entities.entity_ids
        now = dt_util.utcnow()

        status_state = hass.states.get(ids.get(CHARGER_ROLE_STATUS, ""))
        status = status_state.state if status_state is not None else None
        enabled_state = hass.states.get(ids.get(CHARGER_ROLE_ENABLED, ""))
        power_state = hass.states.get(ids.get(CHARGER_ROLE_POWER, ""))
        power_w = _power_w(power_state)
        if power_w is None and CHARGER_ROLE_POWER not in ids:
            # Charger type "Other" (issue #89): the meter's own power sensor.
            power_w = _power_w(_other_power_state(hass, self.entry, self.charger_id))
        current_state = hass.states.get(ids.get(CHARGER_ROLE_SET_CURRENT, ""))
        current_a = read_float_state(current_state)
        if current_a is not None:
            # Easee's set current is the circuit's dynamic limit, which
            # Node-RED sets; left alone it is the circuit's own limit (40 A),
            # while the charger never gives more than 16 A.
            current_a = min(current_a, CHARGER_MAX_CURRENT_A)

        if status == _STATUS_HOLD:
            self._hold_since = self._hold_since or now
        else:
            self._hold_since = None
        held_for = now - self._hold_since if self._hold_since is not None else None
        data.state = (
            map_status(
                status,
                enabled_state.state if enabled_state is not None else None,
                power_w,
                data.state,
                held_for,
                self.manual,
            )
            if status_state is not None
            else None
        )
        data.power_w = power_w
        data.current_a = current_a
        data.power_at = power_state.last_changed if power_state is not None else None
        data.current_at = current_state.last_changed if current_state is not None else None

        energy_entity_id = ids.get(CHARGER_ROLE_SESSION_ENERGY)
        self._follow_energy(energy_entity_id if charger_type == CHARGER_TYPE_EASEE else None)
        energy = _energy_kwh(hass.states.get(energy_entity_id or ""))
        self._update_session(charger_type, status, energy, power_w, now)
        if charger_type == CHARGER_TYPE_EASEE:
            lifetime = _energy_kwh(hass.states.get(ids.get(CHARGER_ROLE_LIFETIME_ENERGY, "")))
            self._check_lifetime(status, lifetime, power_w, now)
        # Issue #206: km per kWh and the daily limit are the car's.
        car = get_car_sessions(self.entry.entry_id).current_car(self.entry, self.charger_id)
        data.km = km_charged(data.session_kwh, car.km_per_kwh if car else DEFAULT_KM_PER_KWH)
        data.remaining = remaining_km(car.daily_limit if car else None, data.km)
        self._update_cost(power_w)
        self._remember_session(power_w, now)

        easee_currents = self._easee_phase_currents(ids)
        data.phase_currents = self._phase_currents(easee_currents, power_w, data.phase_session.phases)
        if data.state == STATE_NO_CAR:
            data.phase_session = PhaseSession()
            return
        reading, source = self._phase_reading(easee_currents, power_w, current_a)
        data.phase_session.update(reading, source, now)

    def _update_cost(self, power_w: float | None) -> None:
        data = self.data
        if data.state == STATE_NO_CAR:
            data.session_cost = SessionCost()
            self._battery_mix = BatteryMix()
            return
        if data.session_kwh is None:
            return
        if data.session_cost is None:
            data.session_cost = SessionCost(known=data.session_kwh <= COST_START_MAX_KWH)
        hass, entry = self.hass, self.entry

        def watts(entity_id: str | None) -> float | None:
            return _power_w(hass.states.get(entity_id)) if entity_id else None

        powers = (
            power_w,
            watts(pv_properties.grid_power_entity_id(hass, entry)),
            watts(pv_properties.battery_power_entity_id(hass, entry)),
            watts(pv_properties.pv_total_entity_id(hass, entry)),
        )
        data.session_cost.update(
            data.session_kwh,
            grid_share(*powers),
            hub_properties.electricity_price(hass, entry),
            battery_share(*powers),
            self._battery_price(),
        )

    def _battery_price(self) -> float:
        """Issue #200: what a kWh from the house battery cost now (kr) --
        its grid part at the average price of the battery's grid energy."""

        def attributes(entity_id: str | None) -> dict:
            state = self.hass.states.get(entity_id) if entity_id else None
            return dict(state.attributes) if state is not None else {}

        ledger = attributes(pv_properties.battery_data_entity_id(self.hass, self.entry))
        grid_part = self._battery_mix.update(
            *(
                _float(ledger.get(key))
                for key in ("grid_afladning_pct_cum", "total_afladning_pct_cum", "soc_grid", "soc_pv")
            )
        )
        price = _float(
            attributes(hub_properties.savings_data_entity_id(self.hass, self.entry)).get("grid_pool_price")
        )
        if price is None:
            # The pool is booked once an hour: the ledger's own prices
            # until then (0 = a point from the sun).
            prices = [cell for cell in ledger.get("soc_cells") or [] if cell]
            price = sum(prices) / len(prices) if prices else 0.0
        return grid_part * price

    def _remember_session(self, power_w: float | None, now: datetime) -> None:
        """Keep what the car has charged for after it has left."""
        data = self.data
        if data.state == STATE_NO_CAR:
            if self._current_session is not None:
                data.last_session = self._current_session
                self._current_session = None
        elif data.km and data.session_kwh:
            charging = power_w is not None and power_w >= CHARGING_MIN_W
            end = now if charging or self._current_session is None else self._current_session.end
            self._current_session = LastSession(
                round(data.session_kwh, 3), data.km, end, data.session_cost.total(data.session_kwh)
            )
        data.session_end = self._current_session.end if self._current_session is not None else None

    def _easee_phase_currents(self, ids: dict[str, str]) -> tuple[float, float, float] | None:
        current_state = self.hass.states.get(ids.get(CHARGER_ROLE_PHASE_CURRENT, ""))
        if current_state is None or current_state.state in ("unknown", "unavailable"):
            return None
        currents = [_float(current_state.attributes.get(name)) for name in EASEE_PHASE_CURRENT_ATTRIBUTES]
        if any(value is None for value in currents):
            return None
        return tuple(currents)

    @staticmethod
    def _phase_currents(
        easee_currents: tuple[float, float, float] | None, power_w: float | None, phases: int | None
    ) -> tuple[float, float, float] | None:
        """Issue #196: the charger's current per phase, for learning which
        house phase it is on. Without Easee's own, the power is put on P1
        (or spread over three phases when the session measured three)."""
        if easee_currents is not None:
            return easee_currents
        if power_w is None:
            return None
        if phases == 3:
            return (power_w / 3 / 230,) * 3
        return (max(power_w, 0.0) / 230, 0.0, 0.0)

    def _phase_reading(
        self,
        easee_currents: tuple[float, float, float] | None,
        power_w: float | None,
        current_a: float | None,
    ) -> tuple[int | None, str | None]:
        """The phases the car draws right now, and from what."""
        if power_w is None or power_w < CHARGING_MIN_W:
            return None, None
        if easee_currents is not None:
            return phases_from_current(list(easee_currents)), PHASE_SOURCE_CURRENT
        return phases_from_power(power_w, current_a), PHASE_SOURCE_POWER


def _other_power_state(hass: HomeAssistant, entry: ConfigEntry, charger_id: str):
    for source_charger_id, source in charger_properties.consumption_sources(hass, entry):
        if source_charger_id == charger_id:
            power_entity_id = charger_properties.charger_power_entity_id(hass, source)
            return hass.states.get(power_entity_id) if power_entity_id else None
    return None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _booked(cost: SessionCost | None) -> list[float] | None:
    """[kr, kWh] booked so far, or None when the cost isn't known."""
    return [round(cost.kr, 4), round(cost.booked_kwh, 3)] if cost is not None and cost.known else None


def _session(kwh, km, end, cost) -> LastSession | None:
    """A LastSession from a sensor's saved values, or None."""
    kwh, km, end = _float(kwh), _float(km), dt_util.parse_datetime(str(end))
    if kwh is None or km is None or end is None:
        return None
    return LastSession(kwh, round(km), end, _float(cost))


def _power_w(state) -> float | None:
    """A power sensor's value in W (Easee and Wallbox report kW)."""
    value = read_float_state(state)
    if value is None:
        return None
    return value * 1000 if state.attributes.get("unit_of_measurement") == "kW" else value


def _energy_kwh(state) -> float | None:
    """An energy sensor's value in kWh."""
    value = read_float_state(state)
    if value is None:
        return None
    return value / 1000 if state.attributes.get("unit_of_measurement") == "Wh" else value


# ---------------------------------------------------------------------------
# Sensors (PwM Charger1/2).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ChargerDataSensorDescription(SensorEntityDescription):
    """A charger sensor's value (and attributes) from ChargerData."""

    value_fn: Callable[[ChargerData], object]
    attributes_fn: Callable[[ChargerData], dict] | None = None


PwM_CHARGER_DATA_SENSORS: list[ChargerDataSensorDescription] = [
    # Old key="ladeboks_1_tilstand" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 tilstand" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="state",
        name="State",
        icon="mdi:information-outline",
        device_class=SensorDeviceClass.ENUM,
        options=STATES,
        value_fn=lambda data: data.state,
    ),
    # Old key="ladeboks_1_effekt" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 effekt" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="power",
        name="Power",
        icon="mdi:flash",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="W",
        suggested_display_precision=0,
        value_fn=lambda data: data.power_w,
    ),
    # Old key="ladeboks_1_ampere" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 ampere" (Ladeboks 2 ... equivalent for Charger2)
    # The current the charger is set to (Easee's dynamic circuit limit,
    # Wallbox's max charging current), as in Node-RED.
    ChargerDataSensorDescription(
        key="current",
        name="Current",
        icon="mdi:current-ac",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="A",
        value_fn=lambda data: data.current_a,
    ),
    # Old key="ladeboks_1_km" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 km" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="km_charged",
        name="Km charged",
        icon="mdi:map-marker-distance",
        native_unit_of_measurement="km",
        value_fn=lambda data: data.km,
        attributes_fn=lambda data: {
            "session_energy_kwh": None if data.session_kwh is None else round(data.session_kwh, 3),
            "reported_session_energy_kwh": data.reported_session_kwh,
            # Not rounded: compared with the charger's own report.
            "ended_session_energy_kwh": data.ended_kwh,
            "earlier_session_energy_kwh": round(data.earlier_session_kwh, 3),
            "energy_before_fall": list(data.before_fall) if data.before_fall else None,
            "lifetime_anchor": list(data.lifetime_anchor) if data.lifetime_anchor else None,
            "session_end": data.session_end.isoformat() if data.session_end else None,
            "session_cost": data.session_cost.total(data.session_kwh) if data.session_cost else None,
            # For the restart: all that is booked, also when the cost isn't
            # shown.
            "session_cost_booked": _booked(data.session_cost),
            "last_session_cost": data.last_session.cost if data.last_session else None,
            "last_session_energy_kwh": data.last_session.kwh if data.last_session else None,
            "last_session_km": data.last_session.km if data.last_session else None,
            "last_session_end": data.last_session.end.isoformat() if data.last_session else None,
        },
    ),
    # Old key="ladeboks_1_mangler" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 mangler" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="remaining",
        name="Remaining",
        icon="mdi:progress-question",
        native_unit_of_measurement="km",
        value_fn=lambda data: data.remaining,
    ),
    # Old key="ladeboks_1_antal_faser" (number, ladeboks_2_... for Charger2)
    # Issue #192: measured, not set -- None while not charging.
    ChargerDataSensorDescription(
        key="charging_phases",
        name="Charging phases",
        icon="mdi:sine-wave",
        value_fn=lambda data: data.phase_session.phases,
        attributes_fn=lambda data: {
            "car_phases": data.phase_session.car_phases,
            "source": data.phase_session.source,
        },
    ),
]


class PwMngtChargerDataSensor(RestoreEntity, SensorEntity):
    """One of a charger's PwM_CHARGER_DATA_SENSORS."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: ChargerDataSensorDescription,
        entry: ConfigEntry,
        charger: dict,
        tracker: ChargerTracker,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
        self._attr_device_info = charger_device_info(entry, charger)
        self._tracker = tracker

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.entity_description.key == "charging_phases":
            # The car's ceiling survives a restart while it stays plugged in.
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._tracker.restore_car_phases(last_state.attributes.get("car_phases"))
        if self.entity_description.key == "km_charged":
            # The estimate between the charger's energy reports (SessionEnergy).
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._tracker.restore_session_energy(
                    _float(last_state.attributes.get("reported_session_energy_kwh")),
                    _float(last_state.attributes.get("session_energy_kwh")),
                    _float(last_state.attributes.get("earlier_session_energy_kwh")),
                    _float_pair(last_state.attributes.get("energy_before_fall")),
                    _float_pair(last_state.attributes.get("lifetime_anchor")),
                )
                attributes = last_state.attributes
                self._tracker.restore_ended_energy(_float(attributes.get("ended_session_energy_kwh")))
                self._tracker.restore_sessions(
                    _session(
                        attributes.get("session_energy_kwh"),
                        last_state.state,
                        attributes.get("session_end"),
                        attributes.get("session_cost"),
                    ),
                    _session(
                        attributes.get("last_session_energy_kwh"),
                        attributes.get("last_session_km"),
                        attributes.get("last_session_end"),
                        attributes.get("last_session_cost"),
                    ),
                )
                booked = attributes.get("session_cost_booked")
                if isinstance(booked, (list, tuple)) and len(booked) == 2:
                    self._tracker.restore_session_cost(_float(booked[0]), _float(booked[1]))
        self.async_on_remove(self._tracker.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        data = self._tracker.data
        self._attr_native_value = self.entity_description.value_fn(data)
        attributes_fn = self.entity_description.attributes_fn
        self._attr_extra_state_attributes = attributes_fn(data) if attributes_fn else None
        self.async_write_ha_state()


def charger_data_entities(
    entry: ConfigEntry, charger: dict, tracker: ChargerTracker
) -> list[PwMngtChargerDataSensor]:
    """The charger's sensors, sharing one ChargerTracker (also read by the
    charger command, data/charger_command.py)."""
    return [
        PwMngtChargerDataSensor(description, entry, charger, tracker)
        for description in PwM_CHARGER_DATA_SENSORS
    ]
