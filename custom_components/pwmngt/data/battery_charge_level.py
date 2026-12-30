"""Battery charge level: writes select.battery_command directly while
tonight's grid charge (data/battery_charge_decision.py's
battery_charge_status == "yes_today") is running.

Port of Claus's Node-RED function "Bestem ladeeffekt" (tab "Batteri
styring NY"), plus the small "SOC >= target" function and the "Lader
vi?"/"Intern" reset nodes wired around both of them. Confirmed with
Claus (2026-10-14) that writing battery_command here still never talks
to the inverter -- it's the same internal select entity
data/battery_data.py already only *reads* (its "block_charging" check);
nothing in this codebase sends anything to the inverter itself.

select.battery_mode (select.py, Old: select.pv_battery_mode -- declared
in Node-RED but never actually read anywhere there) gates everything
below: while it's "manual", _run_charge_level() and
_maybe_target_reached() both do nothing at all (Claus, 2026-10-14) --
battery_command is then only ever whatever's set by hand.

Node-RED's own trigger graph for "Bestem ladeeffekt" (traced from the
flow export, not guessed):
- Hourly, every hour on the hour, all day (inject "Time", crontab
  "0 0-23 * * *") -> a fixed 30 s delay -> read battery_charge_status
  ("Status") -> only if it's "yes_today" ("Ja (i dag)") -> another fixed
  30 s delay -> run. (The companion "not_calculated"/"yes_today" branch
  there instead re-runs "Skal batteri lades" itself within 14:00-23:30 --
  that's a separate hourly chain on "Skal batteri lades"' own tab, ported
  in data/battery_charge_decision.py's own hourly nudge, not this one.)
- "Hovedsikring overvågning": any of the three main-fuse-load sensors
  (ENTITY_KEY_MAIN_FUSE_LOAD_L1/L2/L3) reaching >= 20 A, while
  battery_command is already one of the charge_now_* options AND
  battery_charge_status is exactly "yes_today" -- rate-limited to at
  most once a minute (Node-RED: delay node, pauseType "rate", drop
  excess messages; ported here as a trailing-edge coalesce, the same
  rate-limit style already used by data/battery_data.py, rather than a
  literal drop).

Each run (_run()) picks one of four outcomes, same ladder as Node-RED's
"Bestem ladeeffekt":
- An abort ("return null" in Node-RED: invalid tariff fuse size,
  charge_wish isn't "yes_today", or target already reached) writes
  nothing at all -- battery_command is left exactly as it was.
- "Charge 75"/"Charge 50"/"Charge 25" (enough amp headroom left, and the
  current hour is one of battery_charge_status's own cheap hours) write
  battery_command unconditionally -- Node-RED's switch wires these three
  straight to their ha-select nodes, no further gate.
- "Intern" (not enough headroom, or the current hour isn't a cheap one)
  only gets written if battery_command IS currently one of the
  charge_now_* options -- i.e. only to actually stop an in-progress
  charge; if we're already not charging, nothing happens (Node-RED: the
  "Lader vi ?" api-current-state node's halt_if sends to output 1,
  which wires to the "Intern" ha-select, exactly when its condition --
  battery_command includes one of the "Lad nu" states -- is TRUE;
  confirmed against zachowj's Current State node docs, which is the
  opposite of what an earlier version of this module assumed).

The "SOC >= target" gate (Node-RED's own small function, node "SOC >=
target", behind trigger-state "SOC når Target value": batteri_soc >=
batteri_target while sensor.pv_battery_charge is "Ja (i dag)") always
resets battery_charge_status back to "not_calculated" -- that part
sends data/battery_charge_decision.py's signal_battery_charge_target_
reached(), unconditionally. It then separately runs through the exact
same "Lader vi ?" gate described above before writing "internal" to
battery_command -- so it only writes "internal" (actually stopping the
charge) when a charge_now_* command is active; otherwise nothing more
happens.

Deliberate difference from Node-RED (issue #15, Claus 2026-11-01): while
a charge_now_* command is active, the battery's own charge power (the
Battery power field) is taken out of the measured fuse loads before the
new level is added. Node-RED counted a running charge twice, so with a
15 kW Growatt "Charge 75" flipped to "Charge 50" and back at ~30 A on a
50 A fuse -- every flip a new inverter command.

Deliberate difference from Node-RED (issue #15, Claus 2026-11-03): a
lower level forced by the fuse (a step down during a cheap hour) is
applied at once, but going up again waits until 10 minutes after the
last such step down. A load spike of a few seconds, or a house load
right at the limit, otherwise flipped 75 -> 50 -> 75 within one minute
(two inverter commands, seen twice on Claus's 2026-11-02 night). A
recheck is scheduled for when the wait ends, so going up doesn't depend
on the fuse trigger (only fires at >= 20 A) or the next hourly run.
Issue #95 (Claus 2026-11-17): when the fuse holds a planned charge hour
at "internal" (Torsten's car charging on a 25 A fuse at 04:00 -- the
fuse trigger stopped the charge 3 minutes after it started), it is
looked at again every 5 minutes for the rest of the hour, so the charge
resumes once there is room -- before, only one recheck after the
10-minute wait, then the next hourly run.
Issue #102 (Claus 2026-11-18): the same 5-minute recheck while the fuse
holds a planned charge hour below "Charge 75" -- Torsten's night charge
started on "Charge 25" next to the car and stayed there for half an hour
after the car stopped, because only a step *down* scheduled a recheck.

Deliberate difference from Node-RED (issue #101, Claus 2026-11-17), one
fuse rule for the automatic and the manual charge (fuse_check()):
- No rounding of the free amps down to whole amps.
- When no level fits under tariff fuse * 0.85, "Charge 25" may still run
  as long as every phase stays under tariff fuse * 0.95.
- A phase sensor picked in the wizard that can't be read blocks the grid
  charge ("internal"); before, it read as 0 A -- all the room there is.
  It going unavailable during a charge runs the fuse check at once.
  Issue #145 (Claus 2026-11-28): so does one that has stood still for
  _FUSE_STALE_FOR (helpers/state_helper.stands_still()) -- a frozen meter
  could hide an overload; last_fuse_check's "stale" names those phases.
- Every command change it makes carries what the check read and decided
  as battery_command's last_fuse_check attribute (select.py).
- Issue #116 (Claus 2026-11-23): a level above the running one needs
  0.5 A more free than it draws (STEP_UP_MARGIN_A) -- with headroom
  right at a level's limit, the charge otherwise flipped between it and
  the level below after every 10-minute wait.
- Issue #220 (Claus 2026-12-24): the running level needs what it measurably
  draws, not its share of Battery max charge effect (power_budget.py's
  level_amps()) -- Rene's "Charge 75" draws 4.6 A, not 5.4 A.

Deliberate difference from Node-RED (issue #22, Claus 2026-11-03): "Skal
batteri lades" plans its hours as if the battery were empty, so there
are nearly always more cheap night hours than needed, and the charge ran
in the first of them -- the target was reached early and the battery
then sat locked for the rest of the night. Now, at the start of a
planned night hour (0-5) before the charge has started, the hour is
skipped (the battery keeps discharging) when the planned night hours
after it are enough to reach the target from the current SoC, counted
at a safe power: the lower of 50 % of the max charge power and what the
fuse allows right now (the charge itself still runs at "Charge 75" when
the fuse allows it). A charge that has started runs on. Safety net: if
the target isn't reached when the last planned hour of the day has
passed, charging goes on in the following night hours, until 06:00 at
the latest. Planned day hours count too (issue #35, see _night_plan()):
they make skipping possible, and no extension happens while one is
still to come.
Issue #157 (Claus 2026-12-02): the extension can also come earlier. At
an unplanned night hour, when the planned hours left can't reach the
target even at "Charge 75" (with the same 10 % margin), the shortfall
goes to the cheapest free night hours left -- the latest of them held in
reserve while there are enough others -- and a picked hour charges on
for the rest of the hour. Torsten 2026-12-02: the car held the planned
hours 0, 1 and 3 back on the fuse; at 02:00 (SoC 30 %, target 100 %)
only hour 3 was left, and the charge ended in the extension 04-05 while
02 had room.

New in PwMngt (issue #166, Claus 2026-12-02): cheapest planned hours
first. The plan counts its hours from an empty battery, so a battery that
isn't empty has more planned hours than it needs. At the start of each
planned hour -- also tonight's from 21 (#159) -- it is skipped when the
cheaper planned hours left can reach the target from the SoC now, with
one hour to spare. Decided again every hour, so an evening that used
more than expected skips fewer hours. Node-RED charges in time order.

New in PwMngt (issue #75, Claus 2026-11-13): today's charge hours.
"Skal batteri lades" can move a planned charge hour to one of today's
remaining hours before 17:00 (today_charge_hours/today_charge_date) while
its status is still "yes_tomorrow". In those hours this module charges as
in a "yes_today" hour, up to the SoC when the first of them started plus
today_charge_pct (at most 95 %) -- the energy the moved hours would have
charged tonight, not tonight's target. It stops the charge when that is
reached or the hours are over, and never reports "target reached" (that
would end tonight's plan).

New in PwMngt (issue #17, Claus 2026-11-03 -- Node-RED had the same gap,
"Bestem ladeeffekt" only ran on "Ja (i dag)"): a manual "Charge now".
Picking a charge_now_* level by hand (the battery card) starts it; the
battery_command select keeps the level in its manual_charge attribute
(restored across a restart) and, while it is set, ignores every command
from the automation -- night charge, sell decision, battery hold,
postpone. It ends only when the user picks another command ("Stop
charging"), when the SoC reaches 100 % -- issue #112: or the SoC chosen
with it on the battery card (pwmngt.charge_now) --, or when the battery has shown no
charge power for 5 minutes while a level was set (the inverter stopped at
its own max SoC; not counted while the fuse holds it at "internal" or in
the first 2 minutes after a new command). Meanwhile the fuse check always
runs, also while battery_mode is "manual" -- it can't be turned off: the
same fuse rule as above, stepping down at once (to "internal" when not
even 25 % fits) and back up towards the chosen level 10 minutes after the
last step down. Checked every 30 s, plus the fuse trigger.

New in PwMngt (issue #37, Claus 2026-11-05): a charge watchdog. Under a
charge command (automatic or manual) the battery must show charge power
(at least 30 % of the commanded power, 300 W) -- when it hasn't for 10
minutes, the command goes to "internal" for 2 minutes and is sent again,
at most 3 times per charge; then a warning in the log, a Repair and on the
battery card, cleared by the next charge that works. Not once the target
(or, manual, 95 %) is reached, nor while Battery power is missing. On
2026-11-05 Rene's Kostal ignored its charge relays all night after a deep
discharge, and nobody knew before the morning.
Issue #146 (Claus 2026-11-29): when its pause is over, the watchdog only
sends the command again while that charge is still wanted -- the target
not reached, and for an automatic charge still a "yes_today" plan or one
of today's charge hours. It also doesn't count within
_WATCHDOG_TAPER_POINTS of the target, where the battery tapers off by
itself. On Torsten's Kostal the battery tapered to ~970 W at 99 %, the
watchdog paused at 05:15, the target was reached at 05:17 while the
command was "internal" (nothing to stop), and the resend then left
"charge_now_75" standing all day.
Issue #172 (Claus 2026-12-03): once the watchdog has resent, only a charge
that brings SoC past the SoC where it stalled counts as working again.
With Growatt's own "AC charge stop SoC" at 90 %, the pause let the battery
cover the house down to 89 %, the resend charged it back to 90 % in a
minute, and that short charge reset the attempts -- release and charge
(two EEPROM writes) every 11-20 minutes all night.

New in PwMngt (issue #146): a safety net. An automatic charge_now_*
command (no manual charge) with no plan behind it -- battery_charge_status
isn't "yes_today" and the hour isn't one of today's charge hours -- for
_UNPLANNED_CHARGE_STOP_SECONDS is stopped ("internal"). This also covers a
restart that restores an old charge command. The wait lets a plan that is
being recalculated settle first.

New in PwMngt (issue #218, Claus 2026-12-23): time to balance the cells. A
grid charge to 100 % (automatic or manual) doesn't stop when SoC shows
100 -- the BMS may still be balancing. It goes on at "Charge 25" (on a
Growatt only a new power, no EEPROM write) until the battery has taken
less than _BALANCE_QUIET_W for _BALANCE_QUIET_SECONDS, at most
_BALANCE_MAX_SECONDS; the plan counts as running until then. The fuse and
the cars (power budget) still go first -- the balancing pauses for them.
Any other command (a sale, "Stop charging") ends it. And from
_BALANCE_NO_SKIP_SOC a running charge to 100 % isn't stopped by a skipped
hour (#22/#166). A target below 100 % stops at once, as in Node-RED.
Topping up (Claus 2026-12-24): the end of the planned hours doesn't stop it
from there either. Kasper's last planned hour ended at 06:00 with the
battery at 99 % and still charging at 2.3 kW, so it never got to 100 % and
the balancing never started. The charge now runs on past the hour until
100 % -- topping up and balancing take at most _BALANCE_MAX_SECONDS
together, so a battery that never shows 100 isn't charged for ever.

New in PwMngt (issue #222, Claus 2026-12-26): a slower night charge. When the
installation's own measured loss makes "Charge 50" in more hours cheaper than
"Charge 75" in fewer, a "yes_today" charge runs that way in the hours 0-5 --
see data/charge_speed.py for the rules. Decided when an hour starts, and kept
for that hour: "Charge 50", "Charge 75", or left out (also a planned hour);
or not at all, and then everything above decides. In a night a car charges,
only in the hours without the car (Claus 2026-12-29). Never near the end of a
charge to 100 % (#218).

New in PwMngt (issue #221, Claus 2026-12-26): "Charge 100" in an hour 0-5
when the cheap hours are too few for a big charge -- the same file has the
rules. Also in a night a car charges, but not in the car's hours.

Deliberate difference from Node-RED (issue #236, Claus 2026-12-30): a battery at or
above the target only ends the night's plan when the charge itself got it
there, or when no planned hour is left (night_plan_done()). Node-RED ended
it at the first SoC reading after midnight, so a battery at 38 % with a
target of 38 % had no plan left at 03:00, when the house had taken it down
to 26 %, and the dear evening hours got nothing.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import event
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.util import dt as dt_util

from ..const import CONF_ENTITY_MAP, DOMAIN, ENTITY_KEY_BATTERY_POWER, ENTITY_KEY_BATTERY_SOC
from ..const import (
    ENTITY_KEY_MAIN_FUSE_LOAD_L1,
    ENTITY_KEY_MAIN_FUSE_LOAD_L2,
    ENTITY_KEY_MAIN_FUSE_LOAD_L3,
)
from ..helpers.state_helper import read_float_state, stands_still
from ..properties import hub_properties, pv_properties
from ..select import (
    ATTR_MANUAL_CHARGE,
    ATTR_MANUAL_CHARGE_TARGET,
    CHARGE_NOW_OPTIONS,
    MANUAL_CHARGE_FULL,
    signal_manual_charge,
    signal_manual_charge_ended,
    signal_set_battery_command,
)
from . import charge_speed
from .battery_car_room import pick_hours, share_of, shares_differ
from .power_budget import (
    CHARGE_SETTLE,
    BatteryWish,
    charge_level_pct,
    get_budget,
    level_amps,
    signal_power_budget,
)
from .battery_charge_decision import (
    HOUR_MARK_CHARGED,
    HOUR_MARK_EXTENDED,
    HOUR_MARK_SKIPPED,
    TONIGHT_START_HOUR,
    auto_detect_tomorrow_prices_entity_id,
    signal_battery_charge_target_reached,
    signal_charge_hour_marked,
    signal_charge_watchdog,
)

LOGGER = logging.getLogger(__name__)

# Node-RED fallbacks for inputs that are missing/unknown.
_TARIFF_FUSE_MARGIN = 0.85  # Node-RED: tarif_sikring * 0.85.
# DIFF (issue #101, Claus 2026-11-17): when no level fits under the limit
# above, the lowest level ("Charge 25") may still run as long as every
# phase stays under this share of the fuse -- a little over PwMngt's own
# limit, never up to the fuse itself.
_LOWEST_LEVEL_FUSE_MARGIN = 0.95
_BATTERY_MAX_CHARGE_FALLBACK = 3000.0  # W
_BATTERY_SOC_FALLBACK = 5.0  # %, Node-RED: parseFloat(...) || 5.
# The "SOC når Target value" trigger-state's own first constraint: the
# raw SoC reading must itself be >= 5 before the function even runs, on
# top of (and independent from) _BATTERY_SOC_FALLBACK above. Happens to
# be the same number in Claus's flow, but a separate knob.
_SOC_TRIGGER_FLOOR = 5.0
_FUSE_OVERLOAD_THRESHOLD = 20.0  # A

# battery_charge_status (data/battery_charge_decision.py) value that
# means tonight's grid charge is wanted. Old: "Ja (i dag)".
_STATUS_YES_TODAY = "yes_today"
# Issue #75: today's charge hours never charge above this SoC (%), the same
# ceiling as the night plan's daytime hours.
_TODAY_CHARGE_CEILING = 95

# battery_command (select.py) options that mean "actively charging from
# the grid right now" -- the "Lader vi ?" gate's own check. Old: "Lad nu
# - 25/50/75/100% effekt".
_ACTIVE_CHARGE_COMMANDS = CHARGE_NOW_OPTIONS
_COMMAND_INTERNAL = "internal"  # Old: "Intern".

# Hourly trigger: two chained fixed 30 s delays (Node-RED: two "delay"
# nodes, pauseType "delay", timeout 30 -- the randomFirst/randomLast
# fields on them are inert, Node-RED only applies those under pauseType
# "random", not "delay").
_HOURLY_FIRST_DELAY_SECONDS = 30
_HOURLY_SECOND_DELAY_SECONDS = 30

# Fuse-overload trigger: at most 1 run/minute (Node-RED: delay node,
# pauseType "rate", rate 1/minute, drop=true).
_FUSE_RATE_LIMIT_SECONDS = 60
# Issue #145: a phase sensor without a new value for this long reads as
# unreadable -- the same 5 minutes the cards warn after.
_FUSE_STALE_FOR = timedelta(minutes=5)

# DIFF (issue #15, Claus 2026-11-03): after the fuse has forced a lower
# level, wait this long before going up again -- see module docstring.
_STEP_UP_HOLD_SECONDS = 10 * 60
# Issue #95/#102: while the fuse holds a planned charge hour at "internal"
# or below "Charge 75" (e.g. a car charging), look again this often, so the
# charge resumes or steps up in the same hour once there is room -- the
# fuse trigger only fires at >= 20 A, never when the load falls.
_FUSE_BLOCKED_RETRY_SECONDS = 5 * 60
# Issue #162: right after a start the phase sensors have no value yet -- a
# charge already running carries on this long instead of being stopped
# for want of data (it ran before the restart; the inverter kept charging
# through it). A new charge still waits for readable phases.
_STARTUP_GRACE = timedelta(minutes=3)

# DIFF (issue #22, Claus 2026-11-03): the night plan -- see module
# docstring. Night = hours 0-5; the safety net stops at 06:00.
_NIGHT_END_HOUR = 6
# Share of the max charge power the skip decision counts on, at most --
# one fuse step below the normal "Charge 75".
_SAFE_CHARGE_SHARE = 0.50
# Same margin data/battery_charge_decision.py plans its hours with.
_CHARGETIME_SAFETY_MARGIN = 1.10
# Issue #35: battery_target_end_time's default (select.py), 16:45.
_DEFAULT_TARGET_END_MINUTES = 16 * 60 + 45
_NIGHT_SKIP = "skip"
_NIGHT_EXTEND = "extend"
# Issue #157: the share of the max charge power ("Charge 75") the
# foreseen extension counts the planned hours left at -- the most they can
# give, so it only acts when the shortfall is certain.
_FORESEE_CHARGE_SHARE = 0.75
# Issue #166: a planned hour is only left out for cheaper ones when they
# have this many hours to spare -- the fuse or a car may hold one back.
_SKIP_RESERVE_HOURS = 1
# Issue #222: at most this many hours a night run at "Charge 50" only to
# measure its loss.
_LEARN_HOURS_PER_NIGHT = 2

# DIFF (issue #17, Claus 2026-11-03): a manual charge -- see module
# docstring. Checked this often while one runs (step up, stop checks); the
# fuse trigger still steps down at once.
_MANUAL_CHECK_SECONDS = 30
# No charge power for this long while a level is set: the inverter has
# stopped on its own max SoC -- end the manual charge.
_MANUAL_IDLE_STOP_SECONDS = 5 * 60
# Don't count the idle time right after a new command: Growatt waits up to
# 30 s per control register before it takes a new one.
_MANUAL_START_GRACE_SECONDS = 2 * 60
# Issue #27: Growatt's battery power lags the phase currents, so right
# after a charge level is set the charge current is in the fuse loads but
# not yet in Battery power. For this long the fuse check counts the
# commanded charge power instead, when that is the larger.
_CHARGE_START_GRACE_SECONDS = CHARGE_SETTLE.total_seconds()
# Below this charge power (W) the battery counts as not charging.
_MANUAL_CHARGING_MIN_W = 100.0
# Issue #37: the "no charge power" stop of a manual charge only counts this
# close to full (the inverter's own max SoC); lower down the charge
# watchdog below resends the command instead.
_MANUAL_IDLE_STOP_MIN_SOC = 95.0

# Issue #37 (Claus, 2026-11-05): the charge watchdog. When the battery
# shows no charge power for _WATCHDOG_WAIT_SECONDS after a charge command
# (or stops charging under one), the command goes to "internal" for
# _WATCHDOG_PAUSE_SECONDS and is then sent again -- at most
# _WATCHDOG_MAX_RETRIES times per charge, then a warning (log, Repair, the
# battery card). Seen on Rene's Kostal on 2026-11-05: after a deep
# discharge it ignored the charge relays all night.
_WATCHDOG_WAIT_SECONDS = 10 * 60
_WATCHDOG_PAUSE_SECONDS = 2 * 60
_WATCHDOG_MAX_RETRIES = 3
# Charging = at least this share of the commanded power, and this much (W).
_WATCHDOG_MIN_SHARE = 0.30
_WATCHDOG_MIN_W = 300.0
_WATCHDOG_ISSUE_ID = "charge_not_responding"
# Issue #146: this close to the target (SoC points) the battery tapers off
# by itself -- the watchdog doesn't count it as not charging.
_WATCHDOG_TAPER_POINTS = 2.0
# Issue #146: an automatic charge command with no plan behind it for this
# long is stopped -- see module docstring.
_UNPLANNED_CHARGE_STOP_SECONDS = 5 * 60
# Issue #218: balancing at 100 % -- see module docstring.
_BALANCE_TARGET = 100.0
_BALANCE_COMMAND = "charge_now_25"
_BALANCE_QUIET_W = 300.0
_BALANCE_QUIET_SECONDS = 10 * 60
_BALANCE_MAX_SECONDS = 90 * 60
_BALANCE_NO_SKIP_SOC = 97.0
# Manual levels, highest first, for stepping down from the chosen one.
_MANUAL_LEVELS = (100, 75, 50, 25)
# "Bestem ladeeffekt"'s levels, highest first (Node-RED: no 100 % -- an hour
# only runs at it when charge_speed.py chose it, issue #221).
_AUTOMATIC_LEVELS = (75, 50, 25)

# Charge levels in order, for "is this a step up or down?". Anything not
# listed (internal, hold_min_soc, block_charging) counts as not charging.
_CHARGE_LEVEL_RANK = {
    "charge_now_25": 1,
    "charge_now_50": 2,
    "charge_now_75": 3,
    "charge_now_100": 4,
}


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


@dataclass
class BatteryChargeLevelInputs:
    """Everything one run reads from Home Assistant, already resolved to
    plain values (Node-RED fallbacks applied by the caller)."""

    charge_wish: str
    # select.tariff_fuse_size's raw value (A), before the 0.85 margin.
    # None if missing/invalid -- Node-RED's own NaN, caught below.
    tariff_fuse_size_raw: float | None
    # Phase loads (A). 0 for a phase not picked in the wizard; None for a
    # picked one that can't be read (issue #101: blocks the grid charge).
    fuse_load_l1: float | None
    fuse_load_l2: float | None
    fuse_load_l3: float | None
    battery_max_charge_raw: float | None
    battery_soc: float | None
    battery_target: float
    # battery_charge_status's own hour_<current hour> attribute (Node-
    # RED: battery_charge[`hour${current_hour}`] === true).
    hour_is_cheap: bool
    # W the battery is charging with right now while a charge_now_*
    # command is active, else 0. DIFF (issue #15): already part of the
    # measured fuse loads, so it is taken out before adding the new level.
    battery_charge_power: float = 0.0
    # DIFF (issue #22): what the night plan needs. current_hour None turns
    # it off (plain Node-RED behaviour).
    current_hour: int | None = None
    # Every hour_<N> attribute of battery_charge_status that is true.
    cheap_hours: frozenset[int] = frozenset()
    battery_size_kwh: float | None = None
    # A charge_now_* command is active right now.
    charging_now: bool = False
    # Battery target end time in minutes after midnight (issue #35); None
    # = _DEFAULT_TARGET_END_MINUTES.
    target_end_minutes: int | None = None
    # Issue #116: the charge level (%) running now, 0 when not charging --
    # a higher one needs STEP_UP_MARGIN_A on top.
    current_pct: int = 0
    # Issue #220: battery_charge_power shows the running level by now.
    charge_settled: bool = False
    # Issue #157: today's hourly prices (hour -> kr/kWh) for picking the
    # cheapest free night hour; empty = pick the earliest.
    prices_today: dict[int, float] | None = None
    # Issue #157: this unplanned hour was already picked by the foreseen
    # extension -- it charges on for the rest of the hour.
    extending_this_hour: bool = False
    # Issue #166: the planned charge hours from this one on (this one
    # included) -> price; tonight's hours (#159) are followed by the
    # night's as 24 + hour. None = the time order of #22 (no prices).
    hours_ahead: dict[int, float] | None = None
    # Issue #166: this hour already charges -- it runs on for the rest of
    # the hour (a skip is only decided when an hour starts).
    charging_this_hour: bool = False
    # Issue #218: the target (100 %) is reached and the cells are balancing.
    balancing: bool = False
    # Issue #218: past the planned hours, on the last points to 100 %.
    topping_up: bool = False
    # Issue #198: the hours a car charges in -> how much of a normal charge
    # hour is left for the battery (battery_car_room.py), keyed as hours_ahead.
    hour_shares: dict[int, float] | None = None
    # Issue #222/#221: the level (%) charge_speed.py chose for this hour, 0 =
    # leave it out for cheaper hours. None = the rules above decide.
    speed_pct: int | None = None

    @property
    def levels(self) -> tuple[int, ...]:
        """The levels this hour may charge at, highest first."""
        if not self.speed_pct:
            return _AUTOMATIC_LEVELS
        return tuple(pct for pct in _MANUAL_LEVELS if pct <= self.speed_pct)


def _amps_per_phase(power_w: float) -> float:
    """Amps per phase for a power spread evenly over three phases at 230 V
    (Node-RED's "(effekt / 3) / 230")."""
    return (power_w / 3) / 230


@dataclass
class FuseCheck:
    """What the main fuse allows right now (issue #101) -- shared by the
    automatic and the manual charge, and shown as battery_command's
    last_fuse_check attribute."""

    # Highest charge level (%) that fits, None when not even the lowest does.
    level_pct: int | None
    # Free amps on the most loaded phase under PwMngt's limit (fuse * 0.85),
    # and under the lowest level's limit (fuse * 0.95). The battery's own
    # grid charge current is taken out first (issue #15).
    headroom: float
    headroom_lowest: float
    # A phase picked in the wizard that can't be read -- nothing fits.
    unreadable: bool


def fuse_check(
    tariff_fuse_size_raw: float,
    loads: tuple[float | None, float | None, float | None],
    battery_max_charge_full: float,
    battery_charge_power: float,
    levels: tuple[int, ...],
    current_pct: int = 0,
    settled: bool = False,
) -> FuseCheck:
    """The highest of levels (%, highest first) that keeps every phase
    under tariff fuse * 0.85; failing that, the lowest of them if it keeps
    every phase under tariff fuse * 0.95 (DIFF, issue #101). Node-RED
    rounded the free amps down to whole amps (math.floor) -- not here: at
    Torsten's 2026-11-17 04:00, 2.3 A free became 2 A, too little for
    "Charge 25" (2.2 A). A level above current_pct (the one running now,
    0 = not charging) needs STEP_UP_MARGIN_A more (DIFF, issue #116),
    so staying on a level is easier than going up to it. Once settled, the
    running level needs what it measurably draws (issue #220)."""
    own_amps = _amps_per_phase(max(battery_charge_power, 0.0))
    unreadable = any(load is None for load in loads)

    def headroom(margin: float) -> float:
        if unreadable:
            return 0.0
        return min(
            tariff_fuse_size_raw * margin - max(load - own_amps, 0.0) for load in loads
        )

    normal = headroom(_TARIFF_FUSE_MARGIN)
    lowest = headroom(_LOWEST_LEVEL_FUSE_MARGIN)

    def amps(pct: int) -> float:
        return level_amps(pct, battery_max_charge_full, current_pct, battery_charge_power, settled)

    level = next((pct for pct in levels if amps(pct) <= normal), None)
    if level is None and levels and amps(levels[-1]) <= lowest:
        level = levels[-1]
    if unreadable:
        level = None
    return FuseCheck(level_pct=level, headroom=normal, headroom_lowest=lowest, unreadable=unreadable)


def _charge_hours_needed(
    battery_soc: float, battery_target: float, battery_size_kwh: float, power_w: float
) -> float:
    """Whole hours to charge from battery_soc up to battery_target at
    power_w, with the same 10 % margin "Skal batteri lades" plans with.
    math.inf when power_w is 0 (the fuse allows nothing right now)."""
    missing_kwh = max(battery_target - battery_soc, 0.0) / 100 * battery_size_kwh
    if missing_kwh <= 0:
        return 0
    if power_w <= 0:
        return math.inf
    return math.ceil(missing_kwh * 1000 * _CHARGETIME_SAFETY_MARGIN / power_w)


def _planned_hours_left(inputs: BatteryChargeLevelInputs, later: list[int]) -> float:
    """The planned hours after this one that count towards the target:
    night hours, and day hours that end by the target end time (issue
    #35 -- the evening needs the target). An hour shared with a car counts
    as the part of it the battery gets (issue #198)."""
    end_minutes = (
        inputs.target_end_minutes
        if inputs.target_end_minutes is not None
        else _DEFAULT_TARGET_END_MINUTES
    )
    return sum(
        share_of(inputs.hour_shares, h)
        for h in later
        if h < _NIGHT_END_HOUR or (h + 1) * 60 <= end_minutes
    )


def _foreseen_extension(
    inputs: BatteryChargeLevelInputs,
    battery_soc: float,
    later: list[int],
    foresee_power_w: float,
) -> bool:
    """Issue #157: charge in this unplanned night hour now, because the
    planned hours left can't reach the target even at "Charge 75"
    (foresee_power_w) -- the fuse held the planned hours back (Torsten's
    car on 2026-12-02: planned 0, 1, 3, the target only reached in the
    extension 04-05, while 02 had room).

    The shortfall goes to the cheapest free night hours left, this one
    included; the latest of them is held in reserve (not picked while
    there are enough others), so the fuse holding back one more hour
    still leaves the safety net an hour before 06:00. Without prices the
    earliest hours are picked."""
    if inputs.extending_this_hour:
        return True
    hour = inputs.current_hour
    needed = _charge_hours_needed(
        battery_soc, inputs.battery_target, inputs.battery_size_kwh, foresee_power_w
    )
    shortfall = needed - _planned_hours_left(inputs, later)
    if shortfall <= 0:
        return False
    free = [h for h in range(hour, _NIGHT_END_HOUR) if h not in inputs.cheap_hours]
    if len(free) > shortfall:
        free = free[:-1]  # the reserve hour
    prices = inputs.prices_today or {}
    cheapest_first = sorted(((h, prices.get(h, math.inf)) for h in free), key=lambda item: (item[1], item[0]))
    return hour in [h for h, _price in pick_hours(cheapest_first, shortfall, inputs.hour_shares)]


def cheaper_hours_suffice(
    current: int,
    hours_ahead: dict[int, float],
    needed: float,
    shares: dict[int, float] | None = None,
) -> bool:
    """Issue #166 (Claus 2026-12-02): the planned hours ahead that are
    cheaper than this one -- or as cheap and earlier -- can charge the
    hours needed, with _SKIP_RESERVE_HOURS to spare. So the cheapest
    planned hours are used and the dearer ones left out, whatever their
    order (the plan counts from an empty battery, so there are nearly
    always more hours than needed -- Claus 2026-12-02: 10 planned, about
    5 needed, the charge started in the dearer hours 21-23)."""
    if needed == math.inf:
        return False
    own = (hours_ahead.get(current, math.inf), current)
    cheaper = sum(
        share_of(shares, hour)
        for hour, price in hours_ahead.items()
        if hour != current and (price, hour) < own
    )
    return cheaper >= needed + _SKIP_RESERVE_HOURS


def _night_plan(
    inputs: BatteryChargeLevelInputs,
    battery_soc: float,
    safe_power_w: float,
    foresee_power_w: float,
    skip_power_w: float = 0.0,
) -> str | None:
    """Issue #22 (see module docstring): _NIGHT_SKIP to leave this planned
    night hour out because the planned hours after it are enough,
    _NIGHT_EXTEND to keep charging in an unplanned night hour when no
    planned hour is left today -- or, issue #157, when the planned hours
    left can't reach the target (_foreseen_extension()) -- or None for the
    plain Node-RED rule.

    DIFF (issue #35, Claus 2026-11-05): "the planned hours after it" are
    the whole day's, not only the night's -- "Skal batteri lades" picks the
    cheapest hours 0-16, so a planned morning hour is cheaper than the
    night hours it beat. For skipping, a day hour only counts when it ends
    by the target end time (the evening needs the target); a charge is
    never extended into the night while planned day hours are still to
    come.

    Issue #166: with prices (hours_ahead), a planned hour -- tonight's
    from 21 (#159), the night's and the day's -- is skipped when the
    cheaper planned hours ahead are enough (cheaper_hours_suffice()), at
    "Charge 75" or what the fuse allows now (skip_power_w). Decided again
    every hour from the SoC then, so an evening that used more than
    expected leaves fewer hours to skip; a charge runs on to the end of
    its hour."""
    hour = inputs.current_hour
    if hour is None or not inputs.battery_size_kwh:
        return None
    if (
        inputs.hour_is_cheap
        and inputs.charging_now
        and inputs.battery_target >= _BALANCE_TARGET
        and battery_soc >= _BALANCE_NO_SKIP_SOC
    ):
        # Issue #218: don't break off the end of a full charge.
        return None
    if inputs.hour_is_cheap and inputs.hours_ahead and hour in inputs.hours_ahead:
        if inputs.charging_this_hour:
            return None
        needed = _charge_hours_needed(
            battery_soc, inputs.battery_target, inputs.battery_size_kwh, skip_power_w
        )
        enough = cheaper_hours_suffice(hour, inputs.hours_ahead, needed, inputs.hour_shares)
        return _NIGHT_SKIP if enough else None
    if hour >= _NIGHT_END_HOUR:
        return None
    if not any(h < _NIGHT_END_HOUR for h in inputs.cheap_hours):
        return None
    later = [h for h in inputs.cheap_hours if h > hour]
    if inputs.hour_is_cheap:
        if inputs.charging_now:
            # Once started, a charge runs on -- skipping now would only
            # add a stop and a start (two inverter commands).
            return None
        needed = _charge_hours_needed(
            battery_soc, inputs.battery_target, inputs.battery_size_kwh, safe_power_w
        )
        return _NIGHT_SKIP if _planned_hours_left(inputs, later) >= needed else None
    if not later or _foreseen_extension(inputs, battery_soc, later, foresee_power_w):
        return _NIGHT_EXTEND
    return None


def calculate_battery_charge_level(
    inputs: BatteryChargeLevelInputs,
) -> tuple[str | None, str | None]:
    """One run of Node-RED's "Bestem ladeeffekt". Returns (the
    battery_command option to apply -- "charge_now_100"/"_75"/"_50"/"_25", or
    "internal" -- or None when Node-RED itself returns null and produces
    no output at all, so the caller must leave battery_command exactly as
    it was; the night plan's verdict for this hour, issue #22: "skip",
    "extend" or None -- shown on the battery card, issue #24).
    """
    if inputs.tariff_fuse_size_raw is None:
        # Node-RED: node.warn(...) + return null.
        return None, None

    battery_max_charge_full = _battery_max_charge_full(inputs.battery_max_charge_raw)

    if inputs.charge_wish != _STATUS_YES_TODAY:
        return None, None

    # DIFF (issue #15): the measured loads already include the battery's
    # own charge current. Node-RED added the new level on top of it, so a
    # running "Charge 75" counted itself twice and flipped to "Charge 50"
    # and back on every fuse check (unnoticed with a 6 kW Kostal, ~6.5 A
    # per phase at 75 %; a 15 kW Growatt draws ~16 A).
    check = automatic_fuse_check(inputs)
    amps_needed_75 = _amps_per_phase(battery_max_charge_full * 0.75)
    # What the night plan may count on per phase: the free amps (at most
    # "Charge 75"), or the lowest level when it only fits under 0.95.
    amps_allowed = 0.0
    if check.level_pct is not None:
        amps_allowed = max(
            min(max(check.headroom, 0.0), amps_needed_75),
            _amps_per_phase(battery_max_charge_full * check.level_pct / 100),
        )

    if inputs.balancing:
        # Issue #218: whatever the hour -- only the fuse holds it back.
        return (_COMMAND_INTERNAL if check.level_pct is None else _BALANCE_COMMAND), None

    battery_soc = (
        inputs.battery_soc if inputs.battery_soc is not None else _BATTERY_SOC_FALLBACK
    )
    if battery_soc >= inputs.battery_target:
        return None, None

    hour_is_cheap = inputs.hour_is_cheap
    if inputs.speed_pct is not None:
        # Issue #222: an unplanned hour is marked as an extended one.
        if inputs.speed_pct == 0:
            return _COMMAND_INTERNAL, _NIGHT_SKIP if hour_is_cheap else None
        return (
            _COMMAND_INTERNAL if check.level_pct is None else f"charge_now_{check.level_pct}",
            None if hour_is_cheap else _NIGHT_EXTEND,
        )
    night_plan = _night_plan(
        inputs,
        battery_soc,
        safe_power_w=min(
            battery_max_charge_full * _SAFE_CHARGE_SHARE,
            amps_allowed * 3 * 230,
        ),
        foresee_power_w=battery_max_charge_full * _FORESEE_CHARGE_SHARE,
        skip_power_w=min(
            battery_max_charge_full * _FORESEE_CHARGE_SHARE,
            amps_allowed * 3 * 230,
        ),
    )
    if inputs.topping_up:
        night_plan = _NIGHT_EXTEND
    if night_plan == _NIGHT_SKIP:
        return _COMMAND_INTERNAL, night_plan
    if night_plan == _NIGHT_EXTEND:
        hour_is_cheap = True

    if not hour_is_cheap:
        return _COMMAND_INTERNAL, night_plan

    if check.level_pct is None:
        return _COMMAND_INTERNAL, night_plan
    return f"charge_now_{check.level_pct}", night_plan


def _battery_max_charge_full(raw: float | None) -> float:
    return raw if raw is not None else _BATTERY_MAX_CHARGE_FALLBACK


def automatic_fuse_check(inputs: BatteryChargeLevelInputs) -> FuseCheck | None:
    """The fuse check of one "Bestem ladeeffekt" run (inputs.levels); None
    without a tariff fuse size."""
    if inputs.tariff_fuse_size_raw is None:
        return None
    return fuse_check(
        inputs.tariff_fuse_size_raw,
        (inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
        _battery_max_charge_full(inputs.battery_max_charge_raw),
        inputs.battery_charge_power,
        inputs.levels,
        inputs.current_pct,
        inputs.charge_settled,
    )


def _fuse_check_attribute(
    tariff_fuse_size_raw: float | None,
    loads: tuple[float | None, float | None, float | None],
    battery_max_charge_raw: float | None,
    battery_charge_power: float,
    check: FuseCheck | None,
    result: str,
    **extra: Any,
) -> dict:
    """battery_command's last_fuse_check attribute (issue #101): what one
    run read and decided -- so a surprising command can be explained
    afterwards from the Recorder (Torsten 2026-11-17 04:01 could not)."""

    def rounded(value: float | None, digits: int = 2) -> float | None:
        return round(value, digits) if value is not None else None

    return {
        "time": dt_util.now().isoformat(timespec="seconds"),
        "result": result,
        "l1": rounded(loads[0]),
        "l2": rounded(loads[1]),
        "l3": rounded(loads[2]),
        "unreadable": check.unreadable if check else None,
        "own_amps": rounded(_amps_per_phase(max(battery_charge_power, 0.0))),
        "tariff_fuse_size": tariff_fuse_size_raw,
        "max_charge_w": battery_max_charge_raw,
        "headroom": rounded(check.headroom) if check else None,
        "headroom_lowest": rounded(check.headroom_lowest) if check else None,
        "level_pct": check.level_pct if check else None,
        **extra,
    }


def fuse_limited(
    result: str,
    night_plan: str | None,
    hour_is_cheap: bool,
    reached: bool,
    top_pct: int = _AUTOMATIC_LEVELS[0],
) -> bool:
    """A charge hour (cheap, or extended by the night plan) the fuse holds
    back while the target isn't reached: at "internal", no room even for
    "Charge 25" (issue #95), or on a level below top_pct, the one it wants
    (issue #102)."""
    held_back = result == _COMMAND_INTERNAL or (
        _CHARGE_LEVEL_RANK.get(result, 0)
        < _CHARGE_LEVEL_RANK[f"charge_now_{top_pct}"]
    )
    return (
        held_back
        and night_plan != _NIGHT_SKIP
        and (hour_is_cheap or night_plan == _NIGHT_EXTEND)
        and not reached
    )


@dataclass
class ManualChargeLevelInputs:
    """What one manual-charge fuse check reads (issue #17)."""

    # The level the user picked, e.g. "charge_now_100".
    requested: str
    tariff_fuse_size_raw: float | None
    # See BatteryChargeLevelInputs (None = picked but unreadable).
    fuse_load_l1: float | None
    fuse_load_l2: float | None
    fuse_load_l3: float | None
    battery_max_charge_raw: float | None
    # W the battery charges with right now (see BatteryChargeLevelInputs).
    battery_charge_power: float = 0.0
    # See BatteryChargeLevelInputs (issues #116 and #220).
    current_pct: int = 0
    charge_settled: bool = False


def manual_fuse_check(inputs: ManualChargeLevelInputs) -> FuseCheck | None:
    """The fuse check of one manual-charge run (the levels up to the
    requested one); None without a tariff fuse size."""
    if inputs.tariff_fuse_size_raw is None:
        return None
    requested_pct = int(inputs.requested.rsplit("_", 1)[1])  # "charge_now_100" -> 100
    return fuse_check(
        inputs.tariff_fuse_size_raw,
        (inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
        _battery_max_charge_full(inputs.battery_max_charge_raw),
        inputs.battery_charge_power,
        tuple(pct for pct in _MANUAL_LEVELS if pct <= requested_pct),
        inputs.current_pct,
        inputs.charge_settled,
    )


def calculate_manual_charge_level(inputs: ManualChargeLevelInputs) -> str | None:
    """The highest level, at most the requested one, that the main fuse
    allows right now -- same fuse rule as "Bestem ladeeffekt" (fuse_check():
    tariff fuse * 0.85, "Charge 25" up to * 0.95, the battery's own charge
    current taken out first, issue #15). "internal" when not even 25 %
    fits; None when the tariff fuse size is missing (no change, same as
    calculate_battery_charge_level())."""
    check = manual_fuse_check(inputs)
    if check is None:
        return None
    if check.level_pct is None:
        return _COMMAND_INTERNAL
    return f"charge_now_{check.level_pct}"


def battery_target_reached(
    battery_soc: float | None, battery_target: float, charge_wish: str
) -> bool:
    """Node-RED's trigger-state "SOC når Target value" constraints plus
    its function "SOC >= target": true only while charge_wish is exactly
    "yes_today" (Old: "Ja (i dag)") and the SoC has reached target --
    AND the trigger-state's own first constraint, a floor of its own on
    the raw SoC reading (new_state.state >= 5) *before* the function
    even runs, independent of the function's internal `|| 5` fallback
    below."""
    soc = battery_soc if battery_soc is not None else _BATTERY_SOC_FALLBACK
    return (
        charge_wish == _STATUS_YES_TODAY
        and soc >= _SOC_TRIGGER_FLOOR
        and soc >= battery_target
    )


def night_plan_done(charging: bool, hour: int, cheap_hours: Collection[int]) -> bool:
    """Whether a reached target ends the plan (see module docstring): the
    charge reached it, or no planned hour is left -- the current one counts,
    the battery may still fall below the target before it is over."""
    return charging or not any(planned >= hour for planned in cheap_hours)


def currently_charging(battery_command: str | None) -> bool:
    """Node-RED's "Lader vi ?" api-current-state halt_if check: true
    while battery_command is one of the charge_now_* options -- this is
    when "internal" actually gets written (see module docstring)."""
    return battery_command in _ACTIVE_CHARGE_COMMANDS


# ---------------------------------------------------------------------------
# Home Assistant wiring. Not an Entity -- nothing displays this, it only
# ever writes to battery_command (select.py) and signals
# data/battery_charge_decision.py. Same role as PwMngtSolarDataCoordinator
# in data/solar_data.py: started/stopped from sensor.py's
# async_setup_entry via entry.async_on_unload().
# ---------------------------------------------------------------------------


class PwMngtBatteryChargeLevelController:
    """Runs calculate_battery_charge_level() on the Node-RED schedule and
    writes select.battery_command. See the module docstring for the
    exact trigger graph and the "Lader vi ?" gate's quirk."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self._entry = entry
        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._soc_entity_id = entity_map.get(ENTITY_KEY_BATTERY_SOC) or None
        self._battery_power_entity_id = entity_map.get(ENTITY_KEY_BATTERY_POWER) or None
        # Fixed L1/L2/L3 order -- each may be None ("Not available" in
        # the wizard), read as 0 (see const.py's ENTITY_KEY_MAIN_FUSE_
        # LOAD_L1/L2/L3 docstring).
        self._fuse_entity_ids_by_phase: list[str | None] = [
            entity_map.get(ENTITY_KEY_MAIN_FUSE_LOAD_L1) or None,
            entity_map.get(ENTITY_KEY_MAIN_FUSE_LOAD_L2) or None,
            entity_map.get(ENTITY_KEY_MAIN_FUSE_LOAD_L3) or None,
        ]
        self._fuse_entity_ids = [
            entity_id for entity_id in self._fuse_entity_ids_by_phase if entity_id
        ]
        # Issue #145: the phases the last read found standing still.
        self._fuse_stale: list[bool] = [False, False, False]
        self._unsubscribers: list = []
        self._pending_hourly_run: Any = None
        self._pending_fuse_run: Any = None
        self._last_fuse_run = None
        self._last_step_down = None
        self._pending_step_up_recheck: Any = None
        # Issue #162: when async_start() ran, whether the last run was held
        # back only because a phase couldn't be read, and the run at the
        # end of the start-up grace.
        self._started_at = dt_util.utcnow()
        self._blocked_unreadable = False
        self._pending_grace_run: Any = None
        # Issue #17: when the battery stopped showing charge power during
        # a manual charge (None while it charges).
        self._manual_idle_since = None
        # Issue #37: the charge watchdog -- see _check_charge_response().
        self._watch_since = None
        self._watch_retries = 0
        self._watch_pause_until = None
        self._watch_resend: str | None = None
        self._watch_manual = False
        self._watch_failed = False
        # Issue #172: SoC when the watchdog first resent (None: no resend
        # in this charge yet).
        self._watch_stall_soc: float | None = None
        # Issue #218: the running balancing at 100 % -- since when, since
        # when the battery has taken (next to) nothing, whether it is a
        # manual charge's, and whether the fuse or the cars paused it.
        self._balance_since = None
        self._balance_quiet_since = None
        self._balance_manual = False
        self._balance_paused = False
        # Issue #218: charging on past the planned hours, to 100 % -- since
        # when, and whether the fuse or the cars paused it.
        self._topup_since = None
        self._topup_paused = False
        # Issue #146: since when a charge command has had no plan behind it.
        self._unplanned_since = None
        # Issue #75: (date, SoC) when today's first charge hour started.
        self._today_charge_start: tuple[str, float] | None = None
        # Issue #157: (date, hour) of the unplanned night hour the night
        # plan extended into -- it charges on for the rest of that hour.
        self._extending_hour: tuple[str, int] | None = None
        # Issue #166: the hour (date, hour) a charge was last decided for --
        # it runs on to the end of that hour -- and the hour whose skip was
        # last logged. The tomorrow prices' entity, found once.
        self._charge_hour: tuple[str, int] | None = None
        self._skip_logged: tuple[str, int] | None = None
        self._tomorrow_prices_entity_id: str | None = None
        # Issue #222: the level chosen for (date, hour, target, a car charges
        # now), and the cars' hours it was chosen with; the date the
        # slower charge is in use; (date, hours) "Charge 50" was measured in.
        self._speed: tuple[tuple[str, int, float, bool], int | None] | None = None
        self._speed_shares: dict[int, float] = {}
        self._slow_night: str | None = None
        # Issue #221: the date "Charge 100" is in use.
        self._boost_night: str | None = None
        self._learned: tuple[str, int] = ("", 0)

        if not self._soc_entity_id:
            LOGGER.warning(
                "PwMngt: no Battery SoC entity configured (Options -> "
                "Solar PV Plant) -- battery_command will never be set by "
                "data/battery_charge_level.py"
            )
        if not self._fuse_entity_ids:
            LOGGER.info(
                "PwMngt: no main-fuse-load entities configured (Options "
                "-> Solar PV Plant) -- the fuse-overload trigger for "
                "data/battery_charge_level.py is disabled; the hourly "
                "trigger still runs"
            )

    @callback
    def async_start(self) -> None:
        """Subscribe to the three Node-RED triggers."""
        self._started_at = dt_util.utcnow()
        self._unsubscribers.append(
            event.async_track_time_change(
                self.hass, self._handle_hourly_trigger, minute=0, second=0
            )
        )
        if self._fuse_entity_ids:
            self._unsubscribers.append(
                event.async_track_state_change_event(
                    self.hass, self._fuse_entity_ids, self._handle_fuse_trigger
                )
            )
        if self._soc_entity_id:
            self._unsubscribers.append(
                event.async_track_state_change_event(
                    self.hass, [self._soc_entity_id], self._handle_soc_trigger
                )
            )
        self._unsubscribers.append(
            event.async_track_time_interval(
                self.hass,
                self._handle_interval,
                timedelta(seconds=_MANUAL_CHECK_SECONDS),
            )
        )
        # Issue #196: the battery's share of the power budget changed.
        self._unsubscribers.append(
            async_dispatcher_connect(
                self.hass, signal_power_budget(self._entry.entry_id), self._handle_budget_changed
            )
        )

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()
        if self._pending_hourly_run is not None:
            self._pending_hourly_run()
            self._pending_hourly_run = None
        if self._pending_fuse_run is not None:
            self._pending_fuse_run()
            self._pending_fuse_run = None
        if self._pending_step_up_recheck is not None:
            self._pending_step_up_recheck()
            self._pending_step_up_recheck = None
        if self._pending_grace_run is not None:
            self._pending_grace_run()
            self._pending_grace_run = None

    # -- triggers ----------------------------------------------------------

    @callback
    def _handle_hourly_trigger(self, _now) -> None:
        # Node-RED: "Time" inject -> fixed 30 s delay -> THEN read
        # battery_charge_status ("Status") -- the status read happens
        # after this first delay, not before it.
        self._pending_hourly_run = event.async_call_later(
            self.hass, _HOURLY_FIRST_DELAY_SECONDS, self._handle_hourly_first_delay
        )

    @callback
    def _handle_hourly_first_delay(self, _now) -> None:
        self._start_topping_up()
        if (
            self._read_charge_status() != _STATUS_YES_TODAY
            and dt_util.now().hour not in self._today_charge_hours()
        ):
            # Issue #75: not one of today's charge hours (any more) -- stop
            # a charge they started.
            self._stop_today_charge()
            # Node-RED: the companion branch here re-runs "Skal batteri
            # lades" itself within 14:00-23:30 -- deliberately left
            # unported, see data/battery_charge_decision.py.
            self._pending_hourly_run = None
            return
        self._pending_hourly_run = event.async_call_later(
            self.hass, _HOURLY_SECOND_DELAY_SECONDS, self._handle_hourly_second_delay
        )

    @callback
    def _handle_hourly_second_delay(self, _now) -> None:
        self._pending_hourly_run = None
        self._run_charge_level()
        # The last planned hour may have ended with the battery still at the
        # target (night_plan_done()) -- the SoC may not change for a while.
        self._maybe_target_reached()

    @callback
    def _handle_fuse_trigger(self, state_event) -> None:
        new_state = state_event.data.get("new_state")
        load = read_float_state(new_state)
        # Issue #101: a phase sensor that stops answering during a charge
        # stops it too (the run reads it as unreadable).
        if load is not None and load < _FUSE_OVERLOAD_THRESHOLD:
            # Issue #162: a phase that is readable again lets a charge it
            # held back start at once, not at the next retry.
            if self._blocked_unreadable and self._fuse_phases_readable():
                self._schedule_rate_limited_run()
            return
        self._run_fuse_check_if_charging()

    def _fuse_phases_readable(self) -> bool:
        return all(
            read_float_state(self.hass.states.get(entity_id)) is not None
            for entity_id in self._fuse_entity_ids
        )

    def _in_startup_grace(self) -> bool:
        return dt_util.utcnow() - self._started_at < _STARTUP_GRACE

    def _schedule_grace_end_run(self) -> None:
        """Issue #162: one run when the start-up grace is over, in case the
        phases never come back -- then the charge stops as before."""
        if self._pending_grace_run is not None:
            return
        remaining = (self._started_at + _STARTUP_GRACE - dt_util.utcnow()).total_seconds()
        self._pending_grace_run = event.async_call_later(
            self.hass, max(remaining, 0.0) + 1, self._handle_grace_end_run
        )

    @callback
    def _handle_grace_end_run(self, _now) -> None:
        self._pending_grace_run = None
        self._run_charge_level()

    def _run_fuse_check_if_charging(self) -> None:
        """The fuse check during a grid charge, at most once a minute."""
        if not currently_charging(self._read_battery_command()):
            return
        if (
            self._read_manual_charge() is None
            and self._read_charge_status() != _STATUS_YES_TODAY
            and dt_util.now().hour not in self._today_charge_hours()
        ):
            return
        self._schedule_rate_limited_run()

    def _schedule_rate_limited_run(self) -> None:
        if self._pending_fuse_run is not None:
            return
        now = dt_util.utcnow()
        if self._last_fuse_run is not None:
            wait = (
                self._last_fuse_run + timedelta(seconds=_FUSE_RATE_LIMIT_SECONDS) - now
            ).total_seconds()
            if wait > 0:
                self._pending_fuse_run = event.async_call_later(
                    self.hass, wait, self._handle_pending_fuse_run
                )
                return
        self._last_fuse_run = now
        self._run_charge_level()

    @callback
    def _handle_pending_fuse_run(self, _now) -> None:
        self._pending_fuse_run = None
        self._last_fuse_run = dt_util.utcnow()
        self._run_charge_level()

    @callback
    def _handle_budget_changed(self) -> None:
        """Issue #196: check again when the battery's share of the power
        budget changes -- only while it wants to charge from the grid."""
        if get_budget(self._entry.entry_id).battery(dt_util.utcnow()) is not None:
            self._schedule_rate_limited_run()

    def _clear_budget_wish(self) -> None:
        get_budget(self._entry.entry_id).set_battery(None, dt_util.utcnow())

    def _apply_budget(
        self,
        result: str,
        wants: bool,
        levels: tuple[int, ...],
        loads: tuple[float | None, float | None, float | None],
        max_charge_raw: float | None,
        own_w: float,
        current_pct: int,
        settled: bool,
    ) -> str:
        """Issue #196: while "Charger control" is on, the battery's grid
        charge shares the main fuse with the ordered car charges -- the
        cars first. Tells the budget what the battery wants and returns
        result lowered to the battery's share (never raised)."""
        budget = get_budget(self._entry.entry_id)
        now = dt_util.utcnow()
        if not budget.active or not wants or not levels:
            budget.set_battery(None, now)
            return result
        budget.set_battery(
            BatteryWish(
                levels=levels,
                max_charge_w=_battery_max_charge_full(max_charge_raw),
                own_w=max(own_w, 0.0),
                current_pct=current_pct,
                settled=settled,
            ),
            now,
        )
        allocation = budget.allocate(self._read_tariff_fuse_size(), loads, now)
        if allocation is None or result not in _ACTIVE_CHARGE_COMMANDS:
            return result
        if allocation.battery_pct is None:
            LOGGER.debug("PwMngt: battery grid charge paused -- the cars use the fuse (power budget)")
            return _COMMAND_INTERNAL
        if charge_level_pct(result) > allocation.battery_pct:
            return f"charge_now_{allocation.battery_pct}"
        return result

    @callback
    def _handle_soc_trigger(self, state_event) -> None:
        old_state = state_event.data.get("old_state")
        new_state = state_event.data.get("new_state")
        if old_state is not None and new_state is not None and old_state.state == new_state.state:
            return
        manual_charge = self._read_manual_charge()
        if manual_charge is not None:
            self._run_manual_charge(manual_charge)
        self._maybe_target_reached()

    @callback
    def _handle_interval(self, _now) -> None:
        self._check_topping_up()
        self._check_balancing()
        manual_charge = self._read_manual_charge()
        if manual_charge is not None:
            self._run_manual_charge(manual_charge)
        else:
            self._manual_idle_since = None
            # Issue #145: a phase that stands still sends no event, so the
            # fuse trigger never sees it -- look for it here instead.
            if self._fuse_phase_stands_still():
                self._run_fuse_check_if_charging()
            self._stop_unplanned_charge()
        self._check_charge_response()

    def _charge_planned_now(self) -> bool:
        """A "yes_today" plan, or one of today's charge hours (issue #75)."""
        return (
            self._read_charge_status() == _STATUS_YES_TODAY
            or dt_util.now().hour in self._today_charge_hours()
        )

    def _stop_unplanned_charge(self) -> None:
        """Issue #146 (see module docstring): stop an automatic charge
        command that has had no plan behind it for a while."""
        if (
            self._watchdog_paused()
            or pv_properties.is_battery_mode_manual(self.hass, self._entry)
            or not currently_charging(self._read_battery_command())
            or self._charge_planned_now()
        ):
            self._unplanned_since = None
            return
        now = dt_util.utcnow()
        if self._unplanned_since is None:
            self._unplanned_since = now
            return
        if (now - self._unplanned_since).total_seconds() < _UNPLANNED_CHARGE_STOP_SECONDS:
            return
        self._unplanned_since = None
        LOGGER.warning(
            "PwMngt: %s without a charge plan (status %s) -- stopping it",
            self._read_battery_command(),
            self._read_charge_status() or "unknown",
        )
        self._today_charge_start = None
        self._clear_budget_wish()
        self._apply_result(_COMMAND_INTERNAL)

    def _fuse_phase_stands_still(self) -> bool:
        now = dt_util.utcnow()
        return any(
            stands_still(self.hass.states.get(entity_id), _FUSE_STALE_FOR, now)
            for entity_id in self._fuse_entity_ids
        )

    # -- runs ----------------------------------------------------------------

    def _run_charge_level(self) -> None:
        if self._watchdog_paused():
            # Issue #37: the watchdog's "internal" pause -- it resends the
            # charge command itself when the pause is over.
            return
        manual_charge = self._read_manual_charge()
        if manual_charge is not None:
            # Issue #17: a manual charge replaces the automatic level --
            # also while battery_mode is "manual" (the fuse check can't be
            # turned off).
            self._run_manual_charge(manual_charge)
            return
        if pv_properties.is_battery_mode_manual(self.hass, self._entry):
            # select.battery_mode (select.py) is "manual" -- see module
            # docstring. battery_command is left exactly as it is.
            self._clear_budget_wish()
            return
        self._start_topping_up()
        topping_up = self._topping_up()
        today_hours = self._today_charge_hours()
        today_hour = dt_util.now().hour in today_hours
        if not today_hour and self._read_charge_status() != _STATUS_YES_TODAY:
            # Issue #75: no plan for this hour -- only a charge today's
            # hours started is stopped (Node-RED wrote nothing here).
            self._clear_budget_wish()
            self._stop_today_charge()
            return
        battery_target = self._today_charge_target() if today_hour else self._read_target()
        if battery_target is None:
            # Not ready yet -- see _read_target()'s own docstring. Leave
            # battery_command as it is and wait for the next trigger.
            return
        now = dt_util.now()
        this_hour = (now.strftime("%Y-%m-%d"), now.hour)
        balancing = self._balancing()
        inputs = BatteryChargeLevelInputs(
            # Issue #75: one of today's charge hours counts as a planned
            # hour of a "yes_today" plan.
            charge_wish=_STATUS_YES_TODAY if today_hour else self._read_charge_status(),
            tariff_fuse_size_raw=self._read_tariff_fuse_size(),
            fuse_load_l1=self._read_fuse_load(0),
            fuse_load_l2=self._read_fuse_load(1),
            fuse_load_l3=self._read_fuse_load(2),
            battery_max_charge_raw=self._read_battery_max_charge(),
            battery_soc=self._read_soc(),
            battery_target=battery_target,
            hour_is_cheap=balancing
            or topping_up
            or today_hour
            or (not today_hours and self._read_hour_is_cheap()),
            balancing=balancing,
            topping_up=topping_up and not balancing,
            battery_charge_power=self._read_grid_charge_power(),
            current_hour=now.hour,
            cheap_hours=frozenset() if today_hours else self._read_cheap_hours(),
            battery_size_kwh=self._read_battery_size(),
            charging_now=currently_charging(self._read_battery_command()),
            target_end_minutes=self._read_target_end_minutes(),
            current_pct=charge_level_pct(self._read_battery_command()),
            charge_settled=self._charge_settled(),
            # The surcharge is the same every hour -- only the order counts.
            prices_today=hub_properties.electricity_prices_today(
                self.hass, self._entry, this_hour[0], surcharge=False
            ),
            extending_this_hour=self._extending_hour == this_hour,
            hours_ahead=self._hours_ahead(now, today_hours),
            hour_shares=self._hour_shares(now),
            charging_this_hour=(
                currently_charging(self._read_battery_command()) and self._charge_hour == this_hour
            ),
        )
        inputs.speed_pct = self._charge_speed(inputs, now)
        result, night_plan = calculate_battery_charge_level(inputs)
        if result is None:
            self._clear_budget_wish()
            return
        reached = (
            not balancing
            and inputs.battery_soc is not None
            and inputs.battery_soc >= battery_target
        )
        # Issue #196: the cars' share of the fuse first.
        result = self._apply_budget(
            result,
            wants=fuse_limited(result, night_plan, inputs.hour_is_cheap, reached, inputs.levels[0])
            or result in _ACTIVE_CHARGE_COMMANDS,
            levels=(charge_level_pct(_BALANCE_COMMAND),) if balancing else inputs.levels,
            loads=(inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
            max_charge_raw=inputs.battery_max_charge_raw,
            own_w=inputs.battery_charge_power,
            current_pct=inputs.current_pct,
            settled=inputs.charge_settled,
        )
        if balancing and result == _COMMAND_INTERNAL:
            self._balance_paused = True
        if self._topup_since is not None:
            self._topup_paused = result == _COMMAND_INTERNAL
        if result in _ACTIVE_CHARGE_COMMANDS:
            self._charge_hour = this_hour
        if night_plan == _NIGHT_SKIP and self._skip_logged != this_hour:
            self._skip_logged = this_hour
            LOGGER.info(
                "PwMngt: charge hour %02d skipped -- cheaper planned hours are enough "
                "(SoC %s %%, target %s %%)",
                now.hour,
                inputs.battery_soc,
                battery_target,
            )
        if night_plan == _NIGHT_EXTEND and not inputs.hour_is_cheap:
            if self._extending_hour != this_hour:
                LOGGER.info(
                    "PwMngt: night charge extended into unplanned hour %02d "
                    "(SoC %s %%, target %s %%)",
                    now.hour,
                    inputs.battery_soc,
                    battery_target,
                )
            self._extending_hour = this_hour
        # Issue #168: today's hours (#159) are marked in their own list --
        # tomorrow's plan can have the same hour.
        self._mark_night_hour(inputs.current_hour, result, night_plan, tonight=today_hour)
        check = automatic_fuse_check(inputs)
        unreadable = bool(check and check.unreadable)
        if (
            unreadable
            and self._in_startup_grace()
            and currently_charging(self._read_battery_command())
            and not reached
        ):
            # Issue #162: keep the charge that was running -- see
            # _STARTUP_GRACE.
            self._blocked_unreadable = True
            self._schedule_grace_end_run()
            return
        # Issue #222: down to the level the hour is to run at -- not the fuse.
        # Issue #221: nor is "Charge 75" after an hour at "Charge 100".
        chosen = charge_level_pct(result) == inputs.levels[0]
        if inputs.hour_is_cheap and not self._step_allowed(result, unreadable or chosen):
            return
        self._apply_result(
            result,
            reached_target=battery_target if reached else None,
            fuse_check=_fuse_check_attribute(
                inputs.tariff_fuse_size_raw,
                (inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
                inputs.battery_max_charge_raw,
                inputs.battery_charge_power,
                check,
                result,
                stale=self._stale_phases(),
                night_plan=night_plan,
                soc=inputs.battery_soc,
                target=battery_target,
            ),
        )
        # Issue #218: "Charge 25" is all the balancing wants.
        held_back = (
            result == _COMMAND_INTERNAL
            if balancing
            else fuse_limited(result, night_plan, inputs.hour_is_cheap, reached, inputs.levels[0])
        )
        self._blocked_unreadable = unreadable and held_back
        if held_back and self._pending_step_up_recheck is None:
            self._schedule_step_up_recheck(_FUSE_BLOCKED_RETRY_SECONDS)

    def _charge_speed(self, inputs: BatteryChargeLevelInputs, now) -> int | None:
        """Issue #222/#221: BatteryChargeLevelInputs.speed_pct, decided once
        per hour (again when the target or the cars' hours change)."""
        hour = now.hour
        today = now.date().isoformat()
        if (
            hour >= _NIGHT_END_HOUR
            or inputs.charge_wish != _STATUS_YES_TODAY
            or inputs.balancing
            or inputs.topping_up
            or inputs.battery_soc is None
            or not inputs.battery_size_kwh
            or (
                inputs.battery_target >= _BALANCE_TARGET
                and inputs.battery_soc >= _BALANCE_NO_SKIP_SOC
            )
        ):
            return None
        # A car plugged in or ordered during the hour decides again at once.
        car_now = self._car_charges_now()
        car_shares = {
            h: share
            for h, share in (inputs.hour_shares or {}).items()
            if hour <= h < _NIGHT_END_HOUR
        }
        key = (today, hour, inputs.battery_target, car_now)
        if (
            self._speed is not None
            and self._speed[0] == key
            and car_shares.keys() == self._speed_shares.keys()
            and not shares_differ(car_shares, self._speed_shares)
        ):
            return self._speed[1]
        # A car that charges outside its planned hours ("Charge now", or
        # longer than planned): nobody knows for how long, so the battery
        # needs its normal speed.
        car_unplanned = car_now and hour not in car_shares
        prices = hub_properties.electricity_prices_today(self.hass, self._entry, today)
        ahead = [h for h in range(hour, _NIGHT_END_HOUR) if h not in inputs.cheap_hours]
        planned = inputs.hours_ahead
        if not planned or any(h not in prices for h in ahead):
            return None
        free = {h: prices[h] for h in ahead}
        need_kwh = (
            (inputs.battery_target - inputs.battery_soc) / 100 * inputs.battery_size_kwh
        )
        losses = pv_properties.charge_losses(self.hass, self._entry)
        max_charge_w = inputs.battery_max_charge_raw
        fast = charge_speed.level_cost(losses, charge_speed.FAST, max_charge_w)
        slow = charge_speed.level_cost(losses, charge_speed.SLOW, max_charge_w)
        level = None
        if not car_unplanned:
            level = charge_speed.choose_level(
                hour,
                planned,
                free,
                need_kwh,
                slow,
                fast,
                running=self._slow_night == today,
                car_shares=car_shares,
            )
        if level is not None:
            self._slow_night = today
        elif not car_now and charge_speed.choose_boost(
            hour,
            planned,
            need_kwh,
            fast,
            charge_speed.boost_cost(losses, max_charge_w),
            inputs.hour_shares or {},
            _NIGHT_END_HOUR,
            running=self._boost_night == today,
        ):
            level = charge_speed.BOOST
            self._boost_night = today
        elif (
            not car_now
            and charge_speed.needs_learning(losses, now.date())
            and self._learned_hours(today) < _LEARN_HOURS_PER_NIGHT
            and charge_speed.may_learn(hour, planned, free, need_kwh, fast, car_shares)
            and calculate_battery_charge_level(inputs)[0] == f"charge_now_{charge_speed.FAST}"
        ):
            level = charge_speed.SLOW
            self._learned = (today, self._learned_hours(today) + 1)
        LOGGER.debug("PwMngt: charge speed for hour %02d: %s (need %.1f kWh)", hour, level, need_kwh)
        self._speed = (key, level)
        self._speed_shares = car_shares
        return level

    def _learned_hours(self, today: str) -> int:
        return self._learned[1] if self._learned[0] == today else 0

    def _car_charges_now(self) -> bool:
        """An ordered car charge runs or waits to start."""
        budget = get_budget(self._entry.entry_id)
        return budget.active and bool(budget.cars)

    def _hour_shares(self, now) -> dict[int, float]:
        """Issue #198: BatteryChargeLevelInputs.hour_shares -- today's hours,
        and tomorrow's as 24 + hour."""
        budget = get_budget(self._entry.entry_id)
        tomorrow = budget.car_shares((now + timedelta(days=1)).date().isoformat())
        return {
            **budget.car_shares(now.date().isoformat()),
            **{24 + hour: share for hour, share in tomorrow.items()},
        }

    def _hours_ahead(self, now, today_hours: frozenset[int]) -> dict[int, float] | None:
        """Issue #166: BatteryChargeLevelInputs.hours_ahead -- the planned
        charge hours from this one on with their price, or None (no
        prices, or one of today's moved day hours, #75, which charge their
        own share). Tonight's hours (#159) are followed by the night's
        planned hours as 24 + hour; a day hour only counts when it ends by
        the target end time (#35)."""
        end_minutes = self._read_target_end_minutes()
        if end_minutes is None:
            end_minutes = _DEFAULT_TARGET_END_MINUTES

        def counts(hour: int) -> bool:
            return hour < _NIGHT_END_HOUR or (hour + 1) * 60 <= end_minutes

        today = now.strftime("%Y-%m-%d")
        prices_today = hub_properties.electricity_prices_today(self.hass, self._entry, today)
        if today_hours:
            if now.hour < TONIGHT_START_HOUR:
                return None
            if self._tomorrow_prices_entity_id is None:
                self._tomorrow_prices_entity_id = auto_detect_tomorrow_prices_entity_id(self.hass)
            prices_tomorrow = hub_properties.electricity_prices_tomorrow(
                self.hass, self._entry, self._tomorrow_prices_entity_id
            )
            tonight = {h: prices_today.get(h) for h in today_hours if h >= now.hour}
            night = {24 + h: prices_tomorrow.get(h) for h in self._read_cheap_hours() if counts(h)}
            ahead = {**tonight, **night}
        else:
            ahead = {
                h: prices_today.get(h)
                for h in self._read_cheap_hours()
                if h >= now.hour and counts(h)
            }
        if not ahead or any(price is None for price in ahead.values()):
            return None
        return ahead

    def _mark_night_hour(
        self, hour: int | None, result: str, night_plan: str | None, tonight: bool = False
    ) -> None:
        """Issue #24: tells battery_charge_status which planned night hour
        the night plan (#22) skipped, and which unplanned one it charged
        in, for the battery card. A skipped hour that starts charging later
        on (the SoC fell further) is reported as charged and unmarked."""
        if hour is None:
            return
        if night_plan == _NIGHT_SKIP:
            mark = HOUR_MARK_SKIPPED
        elif result in _ACTIVE_CHARGE_COMMANDS:
            mark = HOUR_MARK_EXTENDED if night_plan == _NIGHT_EXTEND else HOUR_MARK_CHARGED
        else:
            return
        async_dispatcher_send(
            self.hass, signal_charge_hour_marked(self._entry.entry_id), mark, hour, tonight
        )

    def _run_manual_charge(self, requested: str) -> None:
        """Issue #17 (see module docstring): stop when full or the battery
        has stopped charging on its own, otherwise hold the requested
        level as far as the main fuse allows."""
        soc = self._read_soc()
        target = self._read_manual_charge_target()
        balancing = self._balancing()
        if balancing:
            requested = _BALANCE_COMMAND
        elif soc is not None and soc >= target:
            self._end_manual_charge(f"SoC reached {target:g} %")
            return
        if not balancing and self._manual_charge_idle_too_long():
            self._end_manual_charge("no charge power for 5 minutes")
            return
        if self._watchdog_paused():
            return
        inputs = ManualChargeLevelInputs(
            requested=requested,
            tariff_fuse_size_raw=self._read_tariff_fuse_size(),
            fuse_load_l1=self._read_fuse_load(0),
            fuse_load_l2=self._read_fuse_load(1),
            fuse_load_l3=self._read_fuse_load(2),
            battery_max_charge_raw=self._read_battery_max_charge(),
            battery_charge_power=self._read_grid_charge_power(),
            current_pct=charge_level_pct(self._read_battery_command()),
            charge_settled=self._charge_settled(),
        )
        unreadable = any(
            load is None for load in (inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3)
        )
        self._blocked_unreadable = unreadable
        if (
            unreadable
            and self._in_startup_grace()
            and currently_charging(self._read_battery_command())
        ):
            # Issue #162: as for a planned charge -- see _STARTUP_GRACE.
            # Claus 2026-12-26: a "Charge now" was stopped for 82 s by a
            # restart.
            self._schedule_grace_end_run()
            return
        result = calculate_manual_charge_level(inputs)
        if result is not None:
            # Issue #196: the cars' share of the fuse first.
            requested_pct = charge_level_pct(requested)
            result = self._apply_budget(
                result,
                wants=True,
                levels=tuple(pct for pct in _MANUAL_LEVELS if pct <= requested_pct),
                loads=(inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
                max_charge_raw=inputs.battery_max_charge_raw,
                own_w=inputs.battery_charge_power,
                current_pct=inputs.current_pct,
                settled=inputs.charge_settled,
            )
        if balancing and result == _COMMAND_INTERNAL:
            self._balance_paused = True
        if result is None or result == self._read_battery_command():
            return
        if not self._step_allowed(result, unreadable):
            return
        async_dispatcher_send(
            self.hass,
            signal_manual_charge(self._entry.entry_id),
            result,
            _fuse_check_attribute(
                inputs.tariff_fuse_size_raw,
                (inputs.fuse_load_l1, inputs.fuse_load_l2, inputs.fuse_load_l3),
                inputs.battery_max_charge_raw,
                inputs.battery_charge_power,
                manual_fuse_check(inputs),
                result,
                stale=self._stale_phases(),
                requested=requested,
            ),
        )

    def _manual_charge_idle_too_long(self) -> bool:
        """True once a charge level has been set for a while and the
        battery has shown no charge power for _MANUAL_IDLE_STOP_SECONDS --
        the inverter has stopped at its own max SoC. Not counted while the
        fuse holds the charge at "internal", nor right after a new command."""
        now = dt_util.utcnow()
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        command = self.hass.states.get(entity_id) if entity_id else None
        soc = self._read_soc()
        if (
            command is None
            or soc is None
            or soc < _MANUAL_IDLE_STOP_MIN_SOC
            or not currently_charging(command.state)
            or (now - command.last_changed).total_seconds() < _MANUAL_START_GRACE_SECONDS
            or self._battery_is_charging()
        ):
            self._manual_idle_since = None
            return False
        if self._manual_idle_since is None:
            self._manual_idle_since = now
        return (now - self._manual_idle_since).total_seconds() >= _MANUAL_IDLE_STOP_SECONDS

    def _battery_is_charging(self) -> bool:
        """True while Battery power shows charging -- and while it is
        missing, so an unavailable sensor never ends a manual charge."""
        power = self._read_battery_power()
        if power is None:
            return True
        # Normalized: positive = discharging, so charging is negative.
        return -power >= _MANUAL_CHARGING_MIN_W

    def _end_manual_charge(self, reason: str) -> None:
        LOGGER.info("PwMngt: manual battery charge ended -- %s", reason)
        self._manual_idle_since = None
        self._clear_budget_wish()
        # Issue #219: straight to the Growatt hold when it would take over
        # anyway, as an automatic charge does (_apply_result()).
        soc = self._read_soc()
        limit = self._read_min_soc()
        if soc is not None and limit is not None and limit >= soc - 1:
            # battery_data runs on the same SoC change and may not have
            # published it yet. Only one point: unlike the night charge, the
            # target of a manual charge isn't itself protected.
            limit = max(limit, soc)
        async_dispatcher_send(
            self.hass,
            signal_manual_charge_ended(self._entry.entry_id),
            self._stop_command(soc, limit),
        )

    def _read_min_soc(self) -> float | None:
        """battery_data's minimum SoC (%)."""
        data_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(data_id)) if data_id else None

    def _stop_command(self, soc: float | None, limit: float | None) -> str:
        """The command a charge ends with (battery_hold.stop_command())."""
        # Imported here: battery_hold imports solar_data, like in
        # battery_data.
        from .battery_hold import stop_command

        return stop_command(self.hass, self._entry, soc, limit)

    # -- balancing at 100 % (issue #218) -------------------------------------

    def _start_topping_up(self) -> None:
        """A planned charge to 100 % is still running at 97 % or more when its
        planned hours are over: let it run on (see module docstring)."""
        if (
            self._topup_since is not None
            or self._balance_since is not None
            or self._watchdog_paused()
            or self._read_manual_charge() is not None
            or pv_properties.is_battery_mode_manual(self.hass, self._entry)
            or not currently_charging(self._read_battery_command())
        ):
            return
        hour = dt_util.now().hour
        if self._read_charge_status() == _STATUS_YES_TODAY:
            if self._read_hour_is_cheap():
                return
            target = self._read_target()
        else:
            tonight = self._today_charge_hours()
            if hour <= TONIGHT_START_HOUR or hour in tonight or hour - 1 not in tonight:
                return
            target = self._today_charge_target()
        soc = self._read_soc()
        if (
            target is None
            or target < _BALANCE_TARGET
            or soc is None
            or soc < _BALANCE_NO_SKIP_SOC
        ):
            return
        self._topup_since = dt_util.utcnow()
        self._topup_paused = False
        LOGGER.info("PwMngt: battery at %g %% after the planned hours -- charging on to 100 %%", soc)

    def _topping_up(self) -> bool:
        """Still topping up -- not once a sale or "Stop charging" took over."""
        if self._topup_since is None:
            return False
        command = self._read_battery_command() or ""
        if currently_charging(command):
            return True
        if self._watchdog_paused():
            return True
        if self._topup_paused and not command.startswith("discharge_now_"):
            return True
        self._clear_topping_up()
        return False

    def _clear_topping_up(self) -> None:
        self._topup_since = None
        self._topup_paused = False

    def _check_topping_up(self) -> None:
        """Every _MANUAL_CHECK_SECONDS: ends it when something else took over,
        the plan or the SoC no longer fits, or the time is up."""
        if not self._topping_up():
            return
        soc = self._read_soc()
        target = self._charge_target()
        if (
            self._read_manual_charge() is not None
            or pv_properties.is_battery_mode_manual(self.hass, self._entry)
            or not self._charge_planned_now()
        ):
            # The ordinary rules stop a charge left behind.
            self._clear_topping_up()
            return
        given_up = (dt_util.utcnow() - self._topup_since).total_seconds() >= _BALANCE_MAX_SECONDS
        if given_up:
            LOGGER.info("PwMngt: battery still at %s %% -- topping up stopped, the time is up", soc)
        elif (soc is None or soc >= _BALANCE_NO_SKIP_SOC) and (target is None or target >= _BALANCE_TARGET):
            return
        self._clear_topping_up()
        self._clear_budget_wish()
        if not self._read_hour_is_cheap():
            self._apply_result(_COMMAND_INTERNAL)

    def _balancing(self) -> bool:
        """True while the cells get time to balance -- and starts it when a
        running charge has reached a target of 100 %."""
        if self._balance_since is not None:
            # Never over another command -- _check_balancing() ends it then.
            return not self._balance_overruled()
        manual = self._read_manual_charge() is not None
        if self._watchdog_paused() or not currently_charging(self._read_battery_command()):
            return False
        if not manual and (
            pv_properties.is_battery_mode_manual(self.hass, self._entry)
            or not self._charge_planned_now()
        ):
            return False
        target = self._charge_target()
        soc = self._read_soc()
        if target is None or target < _BALANCE_TARGET or soc is None or soc < target:
            return False
        self._balance_since = self._topup_since or dt_util.utcnow()
        self._clear_topping_up()
        self._balance_quiet_since = None
        self._balance_manual = manual
        self._balance_paused = False
        LOGGER.info("PwMngt: battery at %g %% -- charging on while the cells balance", soc)
        self._publish_watchdog()
        return True

    def _balance_overruled(self) -> bool:
        """A sale or a stop by hand, not our own pause for the fuse."""
        command = self._read_battery_command() or ""
        if currently_charging(command):
            return False
        return not self._balance_paused or command.startswith("discharge_now_")

    def _clear_balancing(self) -> None:
        if self._balance_since is None:
            return
        self._balance_since = None
        self._balance_quiet_since = None
        self._balance_paused = False
        self._publish_watchdog()

    def _check_balancing(self) -> None:
        """Every _MANUAL_CHECK_SECONDS: starts the balancing (also after a
        restart at 100 %, where SoC sends no change) and ends it."""
        starting = self._balance_since is None
        if starting and not self._balancing():
            return
        manual = self._read_manual_charge() is not None
        if manual != self._balance_manual or (
            not manual
            and (
                pv_properties.is_battery_mode_manual(self.hass, self._entry)
                or not self._charge_planned_now()
            )
        ):
            # Someone else took over, or the plan is gone -- the ordinary
            # rules stop a charge left behind.
            self._clear_balancing()
            return
        if self._balance_overruled():
            self._finish_balancing("another battery command", stop=False)
            return
        if starting and not manual:
            self._run_charge_level()  # Down to "Charge 25".
            return
        charging = currently_charging(self._read_battery_command())
        if charging:
            self._balance_paused = False
        now = dt_util.utcnow()
        if (now - self._balance_since).total_seconds() >= _BALANCE_MAX_SECONDS:
            self._finish_balancing(f"{_BALANCE_MAX_SECONDS // 60} minutes are up")
            return
        power = self._read_battery_power()
        if not charging or power is None or -power >= _BALANCE_QUIET_W:
            self._balance_quiet_since = None
            return
        if self._balance_quiet_since is None:
            self._balance_quiet_since = now
        if (now - self._balance_quiet_since).total_seconds() >= _BALANCE_QUIET_SECONDS:
            self._finish_balancing("the battery takes no more")

    def _finish_balancing(self, reason: str, stop: bool = True) -> None:
        """The charge to 100 % is done -- the same end as a reached target."""
        LOGGER.info("PwMngt: balancing at 100 %% ended -- %s", reason)
        manual = self._balance_manual
        self._clear_balancing()
        if manual:
            self._end_manual_charge(f"balancing done, {reason}")
            return
        self._clear_budget_wish()
        if self._read_charge_status() == _STATUS_YES_TODAY:
            async_dispatcher_send(
                self.hass, signal_battery_charge_target_reached(self._entry.entry_id)
            )
        if stop:
            self._apply_result(_COMMAND_INTERNAL, reached_target=_BALANCE_TARGET)

    # -- charge watchdog (issue #37) -----------------------------------------

    def _watchdog_paused(self) -> bool:
        return self._watch_pause_until is not None and dt_util.utcnow() < self._watch_pause_until

    def _check_charge_response(self) -> None:
        """Issue #37 (see _WATCHDOG_WAIT_SECONDS): runs every
        _MANUAL_CHECK_SECONDS. Resends a charge command the battery doesn't
        follow, and reports when that doesn't help either."""
        now = dt_util.utcnow()
        if self._watch_pause_until is not None:
            if now < self._watch_pause_until:
                return
            option, manual = self._watch_resend, self._watch_manual
            self._watch_pause_until = None
            self._watch_resend = None
            self._watch_since = now
            reason = self._resend_unwanted_reason(manual)
            if reason is not None:
                # Issue #146: the charge ended during the pause -- it stays
                # at "internal", and the next charge starts the count over.
                LOGGER.info("PwMngt: charge watchdog -- not sending %s again: %s", option, reason)
                self._reset_watchdog()
                self._publish_watchdog()
                return
            LOGGER.info("PwMngt: charge watchdog -- sending %s again", option)
            self._send_watchdog_command(option, manual)
            self._publish_watchdog()
            return

        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        command = self.hass.states.get(entity_id) if entity_id else None
        if command is None or not currently_charging(command.state):
            # Not charging on purpose (fuse pause, target reached, internal):
            # the next charge starts the count over.
            if self._watch_since is not None or self._watch_retries:
                self._reset_watchdog()
                self._publish_watchdog()
            return
        if self._watch_since is None:
            self._watch_since = command.last_changed

        if self._charge_target_reached(_WATCHDOG_TAPER_POINTS):
            return
        power = self._read_battery_power()
        if power is None:
            return  # Can't tell -- never act on a missing reading.
        commanded = self._commanded_charge_power(command.state)
        if -power >= max(_WATCHDOG_MIN_W, commanded * _WATCHDOG_MIN_SHARE):
            self._watch_since = now
            if not self._charged_past_stall():
                # Issue #172: only winning back what the pause lost -- the
                # inverter stops at its own limit, the attempts stand.
                return
            if self._watch_failed or self._watch_retries:
                self._watch_retries = 0
                self._watch_stall_soc = None
                self._watch_failed = False
                ir.async_delete_issue(self.hass, DOMAIN, _WATCHDOG_ISSUE_ID)
                self._publish_watchdog()
            return
        if (now - self._watch_since).total_seconds() < _WATCHDOG_WAIT_SECONDS:
            return

        if self._watch_retries < _WATCHDOG_MAX_RETRIES:
            if self._watch_stall_soc is None:
                self._watch_stall_soc = self._read_soc()
            self._watch_retries += 1
            self._watch_resend = command.state
            self._watch_manual = self._read_manual_charge() is not None
            self._watch_pause_until = now + timedelta(seconds=_WATCHDOG_PAUSE_SECONDS)
            LOGGER.warning(
                "PwMngt: the battery isn't charging on %s -- internal for %d s, "
                "then sending it again (attempt %d of %d)",
                command.state,
                _WATCHDOG_PAUSE_SECONDS,
                self._watch_retries,
                _WATCHDOG_MAX_RETRIES,
            )
            self._send_watchdog_command(_COMMAND_INTERNAL, self._watch_manual)
            self._publish_watchdog()
        elif not self._watch_failed:
            self._watch_failed = True
            LOGGER.warning(
                "PwMngt: the battery doesn't respond to %s after %d attempts -- check the inverter",
                command.state,
                _WATCHDOG_MAX_RETRIES,
            )
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                _WATCHDOG_ISSUE_ID,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=_WATCHDOG_ISSUE_ID,
                translation_placeholders={
                    "soc": f"{self._watch_stall_soc:g}" if self._watch_stall_soc is not None else "?"
                },
            )
            self._publish_watchdog()

    def _reset_watchdog(self) -> None:
        """The next charge starts the count over."""
        self._watch_since = None
        self._watch_retries = 0
        self._watch_stall_soc = None

    def _charged_past_stall(self) -> bool:
        """Issue #172: True when no resend has happened yet, or SoC has
        risen past the SoC where the charge stalled (unreadable: False)."""
        if self._watch_stall_soc is None:
            return True
        soc = self._read_soc()
        return soc is not None and soc > self._watch_stall_soc

    def _charge_target_reached(self, margin: float = 0.0) -> bool:
        """The battery stops charging by itself here -- not a fault.
        margin: SoC points below the target that count as reached already
        (issue #146: the battery tapers off before it is full)."""
        soc = self._read_soc()
        if soc is None:
            return False
        target = self._charge_target()
        if target is not None and self._read_manual_charge() is not None:
            target = min(target, _MANUAL_IDLE_STOP_MIN_SOC)
        return target is not None and soc >= target - margin

    def _charge_target(self) -> float | None:
        """The SoC (%) the charge running now goes to; None = not known yet."""
        if self._read_manual_charge() is not None:
            return self._read_manual_charge_target()
        if dt_util.now().hour in self._today_charge_hours():
            return self._today_charge_target()
        return self._read_target()

    def _resend_unwanted_reason(self, manual: bool) -> str | None:
        """Issue #146: why the paused charge command must not be sent again,
        None when it is still wanted."""
        if self._charge_target_reached():
            return "target reached"
        if not manual and not self._charge_planned_now():
            return "no charge plan any more"
        return None

    def _send_watchdog_command(self, option: str | None, manual: bool) -> None:
        """A manual charge keeps its flag (issue #17): its own signal."""
        if option is None:
            return
        signal = signal_manual_charge if manual else signal_set_battery_command
        async_dispatcher_send(self.hass, signal(self._entry.entry_id), option)

    def _publish_watchdog(self) -> None:
        async_dispatcher_send(
            self.hass,
            signal_charge_watchdog(self._entry.entry_id),
            {
                "retries": self._watch_retries,
                "max_retries": _WATCHDOG_MAX_RETRIES,
                "failed": self._watch_failed,
                # Issue #218: shown on the battery card.
                "balancing": self._balance_since is not None,
            },
        )

    def _read_battery_power(self) -> float | None:
        """Battery power, normalized: positive = discharging."""
        return pv_properties.battery_power_w(self.hass, self._entry)

    def _step_allowed(self, result: str, no_wait: bool = False) -> bool:
        """Issue #15's step-up wait (see module docstring): records a step
        down during a cheap hour, and holds back a step up until
        _STEP_UP_HOLD_SECONDS after the last one. Issue #162: a step down
        because a phase couldn't be read is no load to wait out, nor is one
        to the hour's chosen level (issue #222): no_wait."""
        current_rank = _CHARGE_LEVEL_RANK.get(self._read_battery_command() or "", 0)
        result_rank = _CHARGE_LEVEL_RANK.get(result, 0)
        now = dt_util.utcnow()
        if result_rank < current_rank:
            if not no_wait:
                self._last_step_down = now
                self._schedule_step_up_recheck(_STEP_UP_HOLD_SECONDS)
            return True
        if result_rank > current_rank and self._last_step_down is not None:
            remaining = (
                self._last_step_down + timedelta(seconds=_STEP_UP_HOLD_SECONDS) - now
            ).total_seconds()
            if remaining > 0:
                LOGGER.debug(
                    "PwMngt: holding back %s for %.0f s after a fuse step down",
                    result,
                    remaining,
                )
                self._schedule_step_up_recheck(remaining)
                return False
        return True

    def _schedule_step_up_recheck(self, delay_seconds: float) -> None:
        if self._pending_step_up_recheck is not None:
            self._pending_step_up_recheck()
        self._pending_step_up_recheck = event.async_call_later(
            self.hass, delay_seconds + 1, self._handle_step_up_recheck
        )

    @callback
    def _handle_step_up_recheck(self, _now) -> None:
        self._pending_step_up_recheck = None
        self._run_charge_level()

    def _maybe_target_reached(self) -> None:
        if pv_properties.is_battery_mode_manual(self.hass, self._entry):
            return
        if self._read_manual_charge() is None:
            was_balancing = self._balance_since is not None
            if self._balancing():
                # Issue #218: 100 % is reached, but not done yet.
                if not was_balancing:
                    self._run_charge_level()  # Down to "Charge 25".
                return
        if dt_util.now().hour in self._today_charge_hours():
            # Issue #75: today's charge stops at its own target -- without
            # telling "Skal batteri lades", whose plan is tonight's.
            target = self._today_charge_target()
            soc = self._read_soc()
            if target is not None and soc is not None and soc >= target:
                self._apply_result(_COMMAND_INTERNAL, reached_target=target)
            return
        battery_target = self._read_target()
        if battery_target is None:
            # Not ready yet -- see _read_target()'s own docstring. Don't
            # treat an unready value as "target reached".
            return
        if not battery_target_reached(
            self._read_soc(), battery_target, self._read_charge_status()
        ):
            return
        if not night_plan_done(
            currently_charging(self._read_battery_command()),
            dt_util.now().hour,
            self._read_cheap_hours(),
        ):
            return
        async_dispatcher_send(
            self.hass, signal_battery_charge_target_reached(self._entry.entry_id)
        )
        self._apply_result(_COMMAND_INTERNAL, reached_target=battery_target)

    def _apply_result(
        self,
        result: str,
        reached_target: float | None = None,
        fuse_check: dict | None = None,
    ) -> None:
        if reached_target is not None:
            # Issue #196: a reached target wants nothing more from the fuse.
            self._clear_budget_wish()
        if result == _COMMAND_INTERNAL and not currently_charging(self._read_battery_command()):
            # Node-RED's "Lader vi ?" gate: only actually stop a charge
            # that's active -- see module docstring.
            return
        if result == _COMMAND_INTERNAL:
            # Issue #64 (Claus 2026-11-10): straight to the Growatt hold when
            # it would take over anyway -- one EEPROM write instead of two.
            soc = self._read_soc()
            limit = self._read_min_soc()
            if reached_target is not None and soc is not None:
                # The charge stopped at its target: battery_data's
                # protection after a grid charge holds min(SoC, target), but
                # runs on the same SoC change and may not have published it
                # yet -- on 2026-11-11 it still read 49 when the SoC hit 50,
                # so the charge went to "internal", and the hold followed
                # 3.5 min (and 1 %) later.
                limit = max(limit or 0.0, min(soc, reached_target))
            result = self._stop_command(soc, limit)
        self._send_battery_command(result, fuse_check)

    def _send_battery_command(self, option: str, fuse_check: dict | None = None) -> None:
        async_dispatcher_send(
            self.hass, signal_set_battery_command(self._entry.entry_id), option, fuse_check
        )

    # -- input readers (Node-RED fallback when missing/unknown) ------------

    def _today_charge_hours(self) -> frozenset[int]:
        """Issue #75: today's charge hours from battery_charge_status (only
        while it is "yes_tomorrow" and they are dated today), else empty.
        Issue #218: with the current hour while tonight's charge (#159) to
        100 % is finished after them."""
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state != "yes_tomorrow":
            return frozenset()
        if state.attributes.get("today_charge_date") != dt_util.now().strftime("%Y-%m-%d"):
            return frozenset()
        hours = state.attributes.get("today_charge_hours")
        if not isinstance(hours, list) or not hours:
            return frozenset()
        now_hour = dt_util.now().hour
        finishing = self._topup_since is not None or (
            self._balance_since is not None and not self._balance_manual
        )
        if finishing and now_hour > TONIGHT_START_HOUR:
            return frozenset(hours) | {now_hour}
        return frozenset(hours)

    def _today_charge_target(self) -> float | None:
        """Issue #75: the SoC today's charge goes to -- the SoC when its
        first hour started plus today_charge_pct, at most 95 %. The start
        is remembered for the day (a restart takes the SoC then). Issue
        #159: tonight's hours (from TONIGHT_START_HOUR) are the start of
        the night's charge and go to its charge_target."""
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        soc = self._read_soc()
        if dt_util.now().hour >= TONIGHT_START_HOUR:
            try:
                target = float(state.attributes.get("charge_target")) if state is not None else None
            except (TypeError, ValueError):
                target = None
            today = dt_util.now().strftime("%Y-%m-%d")
            if target is not None and soc is not None and (
                self._today_charge_start is None or self._today_charge_start[0] != today
            ):
                # So _stop_today_charge() stops it after the last hour.
                self._today_charge_start = (today, soc)
            return target
        try:
            pct = float(state.attributes.get("today_charge_pct")) if state is not None else None
        except (TypeError, ValueError):
            pct = None
        if pct is None or soc is None:
            return None
        today = dt_util.now().strftime("%Y-%m-%d")
        if self._today_charge_start is None or self._today_charge_start[0] != today:
            self._today_charge_start = (today, soc)
        return min(_TODAY_CHARGE_CEILING, self._today_charge_start[1] + pct)

    def _stop_today_charge(self) -> None:
        """Issue #75: after the last of today's charge hours, stop a charge
        they started (a manual charge is left alone)."""
        if self._today_charge_start is None:
            return
        if self._today_charge_start[0] != dt_util.now().strftime("%Y-%m-%d"):
            return
        if self._read_manual_charge() is not None:
            return
        self._today_charge_start = None
        self._apply_result(_COMMAND_INTERNAL)

    def _read_charge_status(self) -> str:
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in ("unknown", "unavailable"):
            return ""
        return state.state

    def _read_hour_is_cheap(self) -> bool:
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return False
        current_hour = dt_util.now().hour
        return state.attributes.get(f"hour_{current_hour}") is True

    def _read_cheap_hours(self) -> frozenset[int]:
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return frozenset()
        return frozenset(
            hour for hour in range(24) if state.attributes.get(f"hour_{hour}") is True
        )

    def _read_target_end_minutes(self) -> int | None:
        """battery_target_end_time ("16:45") in minutes after midnight."""
        entity_id = pv_properties.battery_target_end_time_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        try:
            hours, minutes = str(state.state).split(":")
            return int(hours) * 60 + int(minutes)
        except (AttributeError, ValueError):
            return None

    def _read_battery_size(self) -> float | None:
        entity_id = pv_properties.battery_size_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _read_battery_command(self) -> str | None:
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state is not None else None

    def _read_manual_charge(self) -> str | None:
        """The level of a running manual charge (issue #17), or None."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        value = state.attributes.get(ATTR_MANUAL_CHARGE) if state is not None else None
        return value if value in CHARGE_NOW_OPTIONS else None

    def _read_manual_charge_target(self) -> float:
        """Issue #112: the SoC (%) a running manual charge stops at -- 100
        when not chosen."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        value = state.attributes.get(ATTR_MANUAL_CHARGE_TARGET) if state is not None else None
        try:
            return float(value) if value is not None else MANUAL_CHARGE_FULL
        except (TypeError, ValueError):
            return MANUAL_CHARGE_FULL

    def _read_tariff_fuse_size(self) -> float | None:
        entity_id = hub_properties.tariff_fuse_size_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _read_fuse_load(self, phase_index: int) -> float | None:
        """A phase's load (A); 0 when no sensor is picked for it. Issue
        #101: None when the picked sensor can't be read -- before, that
        read as 0 A (all the room in the world) and could start a charge."""
        entity_id = self._fuse_entity_ids_by_phase[phase_index]
        self._fuse_stale[phase_index] = False
        if not entity_id:
            return 0.0
        state = self.hass.states.get(entity_id)
        # Issue #145: a frozen value could hide an overload.
        if stands_still(state, _FUSE_STALE_FOR, dt_util.utcnow()):
            self._fuse_stale[phase_index] = True
            return None
        return read_float_state(state)

    def _stale_phases(self) -> list[str]:
        """Issue #145: last_fuse_check's "stale" -- the phases read as
        unreadable because they stood still."""
        return [f"L{index + 1}" for index, stale in enumerate(self._fuse_stale) if stale]

    def _charge_settled(self) -> bool:
        """Issue #220: Battery power is readable and has had time to show
        the running charge level."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        command = self.hass.states.get(entity_id) if entity_id else None
        if command is None or not currently_charging(command.state) or not self._battery_power_entity_id:
            return False
        return (
            read_float_state(self.hass.states.get(self._battery_power_entity_id)) is not None
            and dt_util.utcnow() - command.last_changed >= CHARGE_SETTLE
        )

    def _read_grid_charge_power(self) -> float:
        """W the battery is charging with while a charge_now_* command is
        active -- that power comes from the grid and is already in the
        measured fuse loads. 0 otherwise (a PV charge doesn't load the main
        fuse) and while Battery power is missing."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        command = self.hass.states.get(entity_id) if entity_id else None
        if command is None or not currently_charging(command.state):
            return 0.0
        # Normalized: positive = discharging, so charging is negative.
        measured = max(-(self._read_battery_power() or 0.0), 0.0)
        since_set = (dt_util.utcnow() - command.last_changed).total_seconds()
        if since_set < _CHARGE_START_GRACE_SECONDS:
            # Issue #27 -- see _CHARGE_START_GRACE_SECONDS.
            return max(measured, self._commanded_charge_power(command.state))
        return measured

    def _commanded_charge_power(self, command: str) -> float:
        """W a charge_now_<level> command asks for: level % of Battery max
        charge effect (the same base "Lad nu" uses on the inverter)."""
        try:
            level = float(command.rsplit("_", 1)[1])
        except (IndexError, ValueError):
            return 0.0
        max_charge = self._read_battery_max_charge()
        if max_charge is None:
            max_charge = _BATTERY_MAX_CHARGE_FALLBACK
        return max_charge * level / 100

    def _read_battery_max_charge(self) -> float | None:
        entity_id = pv_properties.battery_max_charge_effect_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _read_soc(self) -> float | None:
        return read_float_state(self.hass.states.get(self._soc_entity_id)) if self._soc_entity_id else None

    def _read_target(self) -> float | None:
        """None while battery_nightly_target hasn't computed a value yet
        (typically: solar_data's own coordinator hasn't run once since a
        restart). DIFF (Claus, 2026-10-15): same restart-bug class already
        fixed in battery_charge_decision.py's own _read_target() (0.3.30)
        -- Node-RED's own fallback here was `|| 0`, but a 0 reads as "SoC
        already >= target", so right after a restart the very next SoC
        update could make _maybe_target_reached() fire immediately,
        telling battery_charge_decision.py the charge target was reached
        before it had even been computed -- wrongly resetting a correctly
        -restored "yes_today" straight back to "not_calculated". Both
        _run_charge_level() and _maybe_target_reached() below now skip
        the run entirely while this is None, instead of computing from a
        0 that only means "not ready"."""
        entity_id = pv_properties.battery_nightly_target_entity_id(self.hass, self._entry)
        target = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        if target is None:
            return None
        # Issue #43: tonight's grid charge goes to the charge decision's
        # charge_target (the part of target tomorrow's PV won't cover).
        # Issue #64: not capped at target -- charge_target is only above it
        # for a sale from the battery (and is itself capped at 95); the cap
        # stopped Claus's charge at 47 instead of 55 on 2026-11-10.
        status_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        status = self.hass.states.get(status_id) if status_id else None
        if status is not None and status.state == "yes_today":
            try:
                return float(status.attributes["charge_target"])
            except (KeyError, TypeError, ValueError):
                pass
        return target
