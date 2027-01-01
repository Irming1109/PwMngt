"""Charger command: what PwMngt wants each charger to do -- a port of
Node-RED's charging control, written to a sensor (issue #193). With
"Charger control" on (PwM EV), charger/control.py writes it to the
chargers (issue #199); off, it is a shadow that can be compared with
Node-RED's own decisions.

Port of Claus's Node-RED charging control on tab "Ladebokse", from
Claus's export dated 28-10-2026 -- Claus's version is the reference:
- "Beregn ladestyrke begge ladebokse" in subflow "Ladebokse fortsat
  ladning" (the running copy -- the one on the tab itself has no output),
  run at most every 45 s while a charger's command is "Fortsæt".
- The start triggers ("1 boks ...", "2 bokse, ladeboks X ...", "Ladeboks
  X, N faser ...") on the 15-minute balance, "Dagtimer 6-20", "Ladeboks X
  parameter check" and "Parametre".
- "Skal lade stoppe?" (price above the charger's PV max price). Unlike
  Node-RED (spot price incl. VAT), PwMngt compares the hour's sale price
  -- what the solar power would earn if sold instead (Claus 2026-12-16).
- Subflows "Start ladeboks X (6A)" (6 A, "opstart" for 10 min) and
  "Faseskift" (6 A on 1 or 3 phases, "faseskift Ja (aktiv)" for 10 min),
  and "Ladeboks X stop 10 min" (a stopped charger may start again after
  10 minutes).
- Issue #194: "Beregninger på nat ladning" (charge tonight and the daily
  charge between midnight and 06), "Check periode 1/2", "Sum" ("lad nu" /
  "lad nat" km) and the manual part of "Beregn ladestyrke" (max ampere,
  phase-up, stop at the ordered km).

    Node-RED sensor                     PwMngt (PwM Charger1/2)
    flow "Ladeboks_X" (beslutning)      sensor charger_command
    select.ladeboks_X_kommando          charger_command: stage
    select.ladeboks_X_opstart           charger_command: stage "startup"
    select.ladeboks_X_faser_bestilt     charger_command: phases
    number.ladeboks_X_antal_faser       sensor charging_phases (measured)
    number.ladeboks_X_lad_nu / lad_nat  charger_command: charge_now_km /
                                        charge_tonight_km (pwmngt.charge_car)
    select.ladeboks_X_pv (Ja/Nej)       charger_command: mode
    select.ladeboks_X_daglig_opladning  the car's daily_charge_limit (#206)
    select.ladeboks_X_periode           the car's charge_period (#206)
    select.ladeboks_X_efterfyld         the car's switch skip_daily_charge_tonight (#217)
    sensor.ladeboks_X_mangler           charger_command: km_remaining

The command is the wanted state, not an event: "charge" with current_a
and phases, or "stop". Node-RED's beslutning codes map onto it: 0 =
stop, 1 = unchanged, 5 = phase down to 1 (or stop), 6-16 = current,
17 = phase up to 3.

Differences from Node-RED (#40, #193):
- A charge PwMngt didn't start is taken over as a solar charge when there
  is surplus, so the decisions follow the same inputs as Node-RED while it
  still steers the chargers; without surplus it is only followed (mode
  "external" -- no stop, no logbook) while "Charger control" is off, and
  stopped while it is on (issue #199, Claus 2026-12-17): an ordered charge
  on the card is then the way to charge from the grid.
- Issue #199 (Claus 2026-12-17): besides Node-RED's fuse check at each
  adjustment (fuse x FUSE_FACTOR, every 45 s), every 10 s check turns a running
  charge down at once by what a phase is above fuse x FUSE_CUT_FACTOR --
  the battery's limit (data/battery_charge_level.py) -- to 6 A at the
  least.
- Issue #196 (Claus 2026-12-17): the ordered charges and the battery's
  grid charge share one power budget (data/power_budget.py) while
  "Charger control" is on -- the cars first; the fuse margin is the
  battery's 0.85 (Node-RED: 0.8), and a charge known to be on one house
  phase is checked on that phase only.
- Orders (#194, Claus 2026-12-15): km (10-490) or full -- until the car
  stops, not Node-RED's 1000 km. An order placed before the car is plugged
  in waits. Unplugging ends "Charge now"; "Charge tonight" is the car's and
  goes with it (#217, car_orders.py). One that hasn't started by its end
  hour (06) is dropped; a night charge running at 06 goes on until it is done.
  "Skip daily charge tonight" (on the car) replaces "efterfyld"; it is for
  one night.
  An ordered charge never stops for want of sun. It takes over a running
  charge on the current and phases it has, and when it ends (km reached or
  cancelled, not a full car) with enough surplus, the charge goes on as a
  solar charge without the stop and its 10 minutes (Claus 2026-12-18).
- Issue #202 (Claus 2026-12-18): a charge is paused when a main fuse phase
  it loads stays above fuse x FUSE_CUT_FACTOR for FUSE_PAUSE_AFTER with
  the charge already at 6 A (Node-RED stayed at 6 A) -- the charger
  without priority first. Its order and km are kept, and it goes on when
  there has been room for 6 A below fuse x FUSE_FACTOR for
  FUSE_RESUME_AFTER.
- Issue #202: what a charger run by its operator draws counts in "Chargers
  max load (Combined)" -- the other charger gets the rest, and is paused
  when that is below 6 A.
- Only Node-RED's "Auto" battery share (no "Ladebokse PV styring"), and
  since issue #197 (Claus 2027-01-01) it follows how far the battery is from
  Battery nightly target instead of fixed SoC steps -- battery_reserve_w().
  It is kept at a solar charge's start and with both chargers running too,
  and rises when the battery would else miss what the house uses 17-21
  (battery_data's evening_reserve) at 17 -- not the whole target: on a big
  battery that left the car almost no sun, and the rest of the night is
  cheap. At 6 A a charge goes on below the reserve, but below "Buffer
  minimum SoC" (which comes first) it goes down to 1 phase, then stops, once
  the battery has got too little for the evening for EVENING_SHORT_FOR.
- Issue #197: while "Prioritize tenants" is on, the surplus and the solar
  share are measured at the main meter, so the tenants get the sun first.
  No solar charge in the hours the battery's plan sells the sun straight to
  the grid (today_direct_hours, #174) -- also with "Charge always".
- Issue #202 (Claus 2026-12-18): while the charger's operator (Enkel
  Energi) runs it, PwMngt only watches -- reason "operator_control", no
  decisions, orders dropped, and charger/control.py writes nothing. A
  charge the operator runs is shown as "external", so the house battery is
  locked as for any charge from the grid.
- The phases used are measured (data/charger_data.py), not ordered; a
  phase-up that the car doesn't follow is retried, and after 2 attempts
  the car's measured phases are its ceiling for the session.
- An ordered charge starts on 3 phases when the car is known to charge on
  more than 1, and goes up to 3 also while both chargers run ordered
  charges (#198, Claus 2026-12-24).
- Issue #198 (Claus 2026-12-21): "Charge tonight" for a number of km
  charges in the cheapest hours before 06 (data/car_night_plan.py) instead
  of from midnight; between two periods the order and its km are kept. A
  car that doesn't start is woken by switching the charger off and on.
- A phase switch is only for Easee: Node-RED stopped a Wallbox instead.
- Node-RED bugs not ported (#191): the second charger's minimum power is
  its own (Node-RED used charger 1's when the battery discharges), and
  the battery buffer compares with battery_data's min SoC (Node-RED read
  sensor.sensor.pv_batteri_min_soc, i.e. 0).
- Mining and the pool heat pump are left out (Node-RED keeps a car
  charging while they run, and starts the pool with the car).

"Charge now" with the house battery (issue #200, Claus 2026-12-29, no
Node-RED port): see data/car_battery.py. battery_way "adapt" follows what
the battery can deliver (adapt_request()) and ends at the stop SoC; "max"
charges at "Charger max load" and goes on from the grid there. The battery's
grid charge, its manual mode, a power cut or the other charger's newer order
ends it the same way (battery_end()). On a Kostal, which can't tell two cars
apart, the battery is off while another car charges from the grid
(battery_waits()).
"""

from __future__ import annotations

import logging
import math
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime, timedelta

from homeassistant.components.logbook import async_log_entry
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import (
    CAR_DAILY_FULL,
    CAR_PERIOD_EVERY_DAY,
    CAR_ONE_PERIOD,
    CAR_PHASES,
    CAR_RANGE_KM_PER_KWH,
    CHARGER_MAX_CURRENT_A,
    CHARGER_TYPE_NOT_INSTALLED,
    CONF_ENTITY_MAP,
    DOMAIN,
    ENTITY_KEY_BATTERY_POWER,
    ENTITY_KEY_GRID_POWER,
    ENTITY_KEY_MAIN_FUSE_LOAD_L1,
    ENTITY_KEY_MAIN_FUSE_LOAD_L2,
    ENTITY_KEY_MAIN_FUSE_LOAD_L3,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_PV_DIRECT_CONSUMPTION,
)
from ..devices import charger_device_info, installed_chargers
from ..helpers.phone_helper import phones, picked_phones
from ..helpers.state_helper import read_float_state
from ..properties import charger_properties, hub_properties, pv_properties
from ..properties.car_properties import Car, async_update_car
from .car_data import (
    CarState,
    CarSessions,
    async_request_data,
    get_car_sessions,
    learned_range_km_per_kwh,
    may_request,
    session_from_dict,
    session_to_dict,
    signal_cars,
)
from . import car_battery
from .battery_car_room import shares_differ
from .power_budget import (
    BUDGET_FACTOR,
    CHARGE_SETTLE,
    CarWish,
    HousePhaseLearner,
    amps_per_phase,
    car_draw_share,
    charge_level_pct,
    estimated_draw_a,
    get_budget,
    phase_name,
    report_is_stale,
    signal_car_hours,
    signal_power_budget,
)
from .charger_data import (
    STATE_ACTIVE_MANUAL,
    STATE_ACTIVE_SOLAR,
    STATE_INACTIVE,
    STATE_NO_CAR,
    STATE_NO_DEMAND,
    STATE_PAUSED,
    STATE_UNKNOWN as CHARGER_STATE_UNKNOWN,
    ChargerTracker,
)

LOGGER = logging.getLogger(__name__)

COMMAND_CHARGE = "charge"
COMMAND_STOP = "stop"
MODE_PV = "pv"
# Issue #194: charges the user has ordered -- "Charge now", "Charge
# tonight" and the daily charge -- and a charge started outside PwMngt.
MODE_MANUAL = "manual"
MODE_TONIGHT = "tonight"
MODE_DAILY = "daily"
# daily_off(): why the daily charge doesn't run tonight.
DAILY_OFF_ORDER = "order"
DAILY_OFF_DONE = "done"
MODE_EXTERNAL = "external"
ORDER_MODES = (MODE_MANUAL, MODE_TONIGHT, MODE_DAILY)
# Issue #198: the night's charges that follow the night plan.
PLANNED_MODES = (MODE_TONIGHT, MODE_DAILY)
# The charger's State reads "Active - manual" in these modes, which locks
# the house battery at once (data/battery_data.py, Node-RED's "Aktiv -
# manuel"). A solar charge keeps #33's lock after 80 s of discharge.
MANUAL_STATE_MODES = (*ORDER_MODES, MODE_EXTERNAL)
WHEN_NOW = "now"
WHEN_TONIGHT = "tonight"
# Issue #198: how "Charge tonight" with "Full" is charged.
WAY_CHEAPEST = "cheapest"
WAY_MIDNIGHT = "midnight"

# Stages -- Node-RED's "kommando" and "opstart" selects.
STAGE_IDLE = "idle"  # Inaktiv: may start
STAGE_STARTUP = "startup"  # opstart: may go up, but never stops, for STARTUP_FOR
STAGE_RUNNING = "running"  # Fortsæt
STAGE_STOPPED = "stopped"  # Stop: no new start for STOP_HOLD

# Reasons -- translated as the "reason" attribute's states.
REASON_NOT_INSTALLED = "not_installed"
REASON_NO_CAR = "no_car"
REASON_NO_DEMAND = "no_demand"
REASON_DEFERRED = "deferred"
REASON_PRICE = "price_above_max"
REASON_WAITING = "waiting_for_surplus"
REASON_WAITING_PRIORITY = "waiting_for_priority"
REASON_START_SURPLUS = "start_surplus"
REASON_START_BATTERY_FULL = "start_battery_full"
REASON_STARTUP = "startup"
REASON_SURPLUS = "surplus"
REASON_UNSTABLE_SUN = "unstable_sun"
REASON_PHASE_DOWN = "phase_down"
REASON_PHASE_UP = "phase_up"
REASON_PHASE_RETRY = "phase_retry"
REASON_PHASE_SWITCHING = "phase_switching"
REASON_BUFFER_LOW = "battery_below_buffer"
REASON_PV_SHARE_LOW = "pv_share_too_low"
REASON_OFFLINE_HOLD = "charger_offline_hold"
REASON_OFFLINE = "charger_offline"
REASON_STOP_HOLD = "stopped_recently"
REASON_MANUAL = "manual_charge"
REASON_TONIGHT = "tonight_charge"
REASON_DAILY = "daily_charge"
REASON_EXTERNAL = "external_charge"
REASON_KM_REACHED = "km_reached"
REASON_CAR_FULL = "car_full"
REASON_ORDER_RESET = "order_reset"
REASON_ORDERED_TONIGHT = "ordered_tonight"
REASON_EXTERNAL_STOPPED = "external_stopped"
REASON_FUSE = "fuse_limit"
REASON_OPERATOR = "operator_control"
REASON_FUSE_PAUSED = "fuse_paused"
REASON_COMBINED = "combined_limit"
REASON_CHEAPER_LATER = "waiting_for_cheap_hours"
REASON_WAKING = "waking_car"
REASON_NOT_STARTING = "car_not_starting"
# Issue #197: the house battery needs the sun first, and the battery's plan
# sells the sun this hour.
REASON_BATTERY_FIRST = "battery_first"
REASON_SUN_SOLD = "sun_sold"
# Issue #200: "Charge now" with the house battery -- running, waiting for it,
# and why it ended (also ChargerControl.battery_note).
REASON_BATTERY_ADAPT = "battery_adapt"
REASON_BATTERY_MAX = "battery_max"
REASON_BATTERY_WAITS = "battery_waits"
REASON_BATTERY_SOC = "battery_stop_soc"
REASON_BATTERY_GRID_CHARGE = "battery_grid_charge"
REASON_BATTERY_TAKEN = "battery_taken"
REASON_BATTERY_UNAVAILABLE = "battery_unavailable"
_BATTERY_REASONS = {car_battery.WAY_ADAPT: REASON_BATTERY_ADAPT, car_battery.WAY_MAX: REASON_BATTERY_MAX}
_ORDER_REASONS = {MODE_MANUAL: REASON_MANUAL, MODE_TONIGHT: REASON_TONIGHT, MODE_DAILY: REASON_DAILY}
REASONS = [
    REASON_NOT_INSTALLED,
    REASON_NO_CAR,
    REASON_NO_DEMAND,
    REASON_DEFERRED,
    REASON_PRICE,
    REASON_WAITING,
    REASON_WAITING_PRIORITY,
    REASON_START_SURPLUS,
    REASON_START_BATTERY_FULL,
    REASON_STARTUP,
    REASON_SURPLUS,
    REASON_UNSTABLE_SUN,
    REASON_PHASE_DOWN,
    REASON_PHASE_UP,
    REASON_PHASE_RETRY,
    REASON_PHASE_SWITCHING,
    REASON_BUFFER_LOW,
    REASON_PV_SHARE_LOW,
    REASON_OFFLINE_HOLD,
    REASON_OFFLINE,
    REASON_STOP_HOLD,
    REASON_MANUAL,
    REASON_TONIGHT,
    REASON_DAILY,
    REASON_EXTERNAL,
    REASON_KM_REACHED,
    REASON_CAR_FULL,
    REASON_ORDER_RESET,
    REASON_ORDERED_TONIGHT,
    REASON_EXTERNAL_STOPPED,
    REASON_FUSE,
    REASON_OPERATOR,
    REASON_FUSE_PAUSED,
    REASON_COMBINED,
    REASON_CHEAPER_LATER,
    REASON_WAKING,
    REASON_NOT_STARTING,
    REASON_BATTERY_FIRST,
    REASON_SUN_SOLD,
    REASON_BATTERY_ADAPT,
    REASON_BATTERY_MAX,
    REASON_BATTERY_WAITS,
    REASON_BATTERY_SOC,
    REASON_BATTERY_GRID_CHARGE,
    REASON_BATTERY_TAKEN,
    REASON_BATTERY_UNAVAILABLE,
]

# Start checks run on every balance update (Node-RED's trigger-state on
# the 15-minute balance, which updates every 10 s); a running charge is
# adjusted at most every ADJUST_EVERY (Node-RED's "Limit" 1 per 45 s).
CHECK_INTERVAL = timedelta(seconds=10)
ADJUST_EVERY = timedelta(seconds=45)
STARTUP_FOR = timedelta(minutes=10)
STOP_HOLD = timedelta(minutes=10)
# "Faseskift": wait for the charge power, then 1 minute before the phases
# are read -- no decisions for the charger meanwhile.
PHASE_SWITCH_PAUSE = timedelta(minutes=2)
# "Faseskift Ja (aktiv)" for 10 min: no new phase-up meanwhile.
PHASE_SWITCH_LOCK = timedelta(minutes=10)
# Issue #193: a phase-up the car doesn't follow is tried again after 4
# minutes -- 2 attempts in all, the first phase-up included (Claus
# 2026-12-17: each attempt is 6 A for ~2 min, and a car that only charges
# on 1 phase got 3).
PHASE_RETRY_AFTER = timedelta(minutes=4)
PHASE_MAX_ATTEMPTS = 2
# Issue #194: a charge started outside PwMngt is followed through a short
# "Paused" -- an Easee pauses for a moment while a charge starts.
EXTERNAL_PAUSE_GRACE = timedelta(minutes=1)
# Issue #198: a car that has waited for its hours may have gone to sleep.
# Not charging WAKE_AFTER from the start, the charger is switched off for
# WAKE_OFF_FOR and on again -- WAKE_MAX times; then it just stays on.
WAKE_AFTER = timedelta(minutes=4)
WAKE_OFF_FOR = timedelta(minutes=1)
WAKE_MAX = 2
# Issue #229: a night's charge that went wrong, for data/car_charge_alert.py
# -- the car never started, or stopped by itself: "No demand", or not
# charging for this long though the charger is on.
FAILURE_NOT_STARTING = "not_starting"
FAILURE_STOPPED_EARLY = "stopped_early"
STALLED_AFTER = timedelta(minutes=10)
# Node-RED waits 6 runs (of 45 s) while a charger is offline.
OFFLINE_HOLD_RUNS = 6
# Issue #194, "Beregninger på nat ladning": charge tonight and the daily
# charge start between midnight and 06 (Node-RED looks every 10 minutes,
# PwMngt every run); one that runs at 06 goes on until it is done, and an
# order for tonight that hasn't started by 06 is dropped (Claus
# 2026-12-15).
NIGHT_END_HOUR = 6
# "Check periode": "Weekdays" are the nights before a working day --
# Monday to Thursday, and Friday until 06 (and Sunday from 07, which the
# night window never reaches).
_WEEKDAY_NIGHTS = (0, 1, 2, 3)
_FRIDAY = 4
# "Dagtimer 6-20".
DAY_START_HOUR = 6
DAY_END_HOUR = 20
# "Parametre": a non-prioritized charger may start after 6 evaluations
# while the prioritized one has no car / is paused / has no demand.
PRIORITY_REPEATS = 6

VOLTAGE = 230.0
# A full phase may read a little above 16 A x 230 V (the grid is often
# 235-240 V) without being two.
_PHASE_POWER_TOLERANCE = 1.1
# A full car may still draw a little (heating, balancing) -- from here it
# really charges (6 A on 1 phase is 1380 W).
_CHARGING_AGAIN_W = 1000
MIN_CURRENT_A = 6
# Node-RED's start thresholds: 1450 / 2900 / 4350 W for 1/2/3 phases.
START_W_PER_PHASE = 1450.0
# The ≥ 100 W trigger before "Ladeboks X parameter check".
START_CHECK_MIN_W = 100.0
# "Ladeboks X parameter check": the surplus must exceed the minimum
# power x the minimum PV share x 1.1.
START_CHECK_MARGIN = 1.1
# The tariff fuse margin -- Node-RED's was 0.8; issue #196 (Claus
# 2026-12-17) gives the battery and the cars one limit, the battery's 0.85.
FUSE_FACTOR = BUDGET_FACTOR
# Issue #199: the fast fuse cut -- a phase above fuse x FUSE_CUT_FACTOR
# turns the charges down at once; the next cut waits FUSE_CUT_HOLD, so the
# chargers can follow before the phases are read again.
FUSE_CUT_FACTOR = 0.95
FUSE_CUT_HOLD = timedelta(seconds=30)
# Issue #202: how long a phase may stay above that with the charge at 6 A
# before it is paused -- time for the house battery to give way first (a
# Growatt takes a new command only every 30 s) -- and how long there must
# be room before it goes on, so the car isn't switched on and off.
FUSE_PAUSE_AFTER = timedelta(seconds=60)
FUSE_RESUME_AFTER = timedelta(minutes=5)
# Two chargers above the combined maximum: the prioritized and the other
# charger's current (A) per maximum.
COMBINED_SPLIT = {16: (10, 6), 20: (14, 6), 25: (16, 9), 30: (16, 14)}
# Issue #197 (Claus 2027-01-01): the W of sun kept for the house battery while
# it misses more than so many points to Battery nightly target. The last is
# also kept above the target, while the battery charges.
BATTERY_SHARE = ((30, 2000.0), (20, 1500.0), (10, 1000.0), (0, 500.0))
# The evening's consumption (17-21) is to be in the battery by this hour; the
# share rises when it must.
BATTERY_EVENING_HOUR = 17
# The last minutes count as this much time, so a point or two missing doesn't
# ask for the battery's full charge power.
BATTERY_EVENING_MIN_TIME = timedelta(minutes=30)
# How long the battery may get too little for the evening with a solar charge
# at 6 A before the charge gives way.
EVENING_SHORT_FOR = timedelta(minutes=10)
# Charging/discharging thresholds on the battery power (W, + = discharge).
BATTERY_CHARGING_W = -50.0
BATTERY_DISCHARGING_W = 1.0
# Two chargers: hold the prioritized charger's current when the inverter
# has less headroom than this (W), and lower it by 1 A below the second.
HEADROOM_HOLD_W = 800.0
HEADROOM_LOWER_W = 200.0
# A big PV shift count makes Node-RED wait 60 / shifts minutes before a
# charge goes down to 1 phase or stops.
UNSTABLE_SUN_SHIFTS = 3
# Issue #200, WAY_ADAPT: the grid's average import (W) that turns the charge
# down, and below which it goes up by about ADAPT_STEP_W. A current the
# battery couldn't deliver isn't tried again for ADAPT_CAP_FOR, so the
# charge doesn't go up and down at the battery's limit.
ADAPT_IMPORT_W = 250.0
ADAPT_ROOM_W = 100.0
ADAPT_STEP_W = 1400.0
ADAPT_CAP_FOR = timedelta(minutes=5)
# The battery really delivers from here -- below it, it hasn't taken over yet
# and its import says nothing about what it can.
ADAPT_BATTERY_W = 500.0
# Still buying at 6 A on 3 phases this long: an Easee goes to 1 phase.
ADAPT_SHORT_FOR = timedelta(minutes=5)
# The grid's average is over this many runs (30 s, shorter than ADJUST_EVERY).
_GRID_SAMPLES = 3
# A Kostal's battery can't tell the cars apart: it is off this long after
# another car last charged from the grid.
BATTERY_WAIT_FOR = timedelta(minutes=2)
_OTHER_CAR_W = 500.0

def signal_car_charge(entry_id: str) -> str:
    """Issue #194: services.py's charge_car / reset_car_charge."""
    return f"{DOMAIN}_{entry_id}_car_charge"


def signal_change_car_battery(entry_id: str) -> str:
    """Issue #200: services.py's set_car_battery."""
    return f"{DOMAIN}_{entry_id}_change_car_battery"


def signal_charger_setting(entry_id: str) -> str:
    """Issue #201: a charger's pause or max sale price was picked -- run at
    once, so the card shows the pause's end without waiting for the next
    10 s check."""
    return f"{DOMAIN}_{entry_id}_charger_setting"


_COMMAND_BLOCK_CHARGING = "block_charging"
_DEFER_INACTIVE = "Inactive"
_DEFER_4_HOURS = "4 hours"
_DEFER_TOMORROW = "Until tomorrow"
_DEFER_HOURS = 4
_CHARGE_ALWAYS = "Charge always"
_BUFFER_NOT_INSTALLED = "Not installed"
_EASEE = "Easee"
_WALLBOX = "Wallbox"
_ACTIVE_STATES = (STATE_ACTIVE_SOLAR, STATE_ACTIVE_MANUAL)
_IDLE_STATES = (STATE_INACTIVE, STATE_PAUSED)
_PRIORITY_FREE_STATES = (STATE_NO_CAR, STATE_PAUSED, STATE_INACTIVE)


# ---------------------------------------------------------------------------
# Inputs and state.
# ---------------------------------------------------------------------------


@dataclass
class ChargerInputs:
    """One charger's readings and settings."""

    charger_id: str
    installed: bool
    charger_type: str | None
    state: str | None
    power_w: float | None
    current_a: float | None
    measured_phases: int | None
    session_phases: int | None
    km_remaining: int | None
    pv_max_price: float | None  # None: "Charge always"
    deferred_until: datetime | None
    # Issue #194.
    km_charged: int | None = None  # this session
    manual_max_a: int = CHARGER_MAX_CURRENT_A  # "Charger max load"
    daily_km: int | None = None  # "Daily charge limit", None: "None"/"Full"
    daily_full: bool = False
    every_day: bool = False  # "Charge period"
    skip_tonight: bool = False  # "Skip daily charge tonight"
    # Issue #202: the charger's operator runs it (None: can't be read now).
    operator_controlled: bool | None = False
    # Issue #196: the house phase (0-2) learned for a 1-phase charge.
    house_phase: int | None = None
    # Issue #206: the phases the car is remembered to charge on.
    car_phases_known: int | None = None
    # Issue #198: "Charge tonight" or the daily charge waits for a cheaper hour
    # (data/car_night_plan.py).
    night_hold: bool = False
    # Issue #235: the car filled up and hasn't charged since -- no daily charge.
    daily_car_full: bool = False
    # Issue #200: the amps the car draws per phase; None while the charger's
    # power is from before its current was last changed.
    draw_a: float | None = None


@dataclass
class SharedInputs:
    """Readings and settings shared by the chargers."""

    now: datetime
    balance_30_sec: float | None
    balance_15_min: float | None
    balance_15_min_with_chargers: float | None
    battery_soc: float | None
    battery_power_w: float | None  # + = discharging
    grid_import_w: float
    battery_min_soc: float
    pv_big_shifts: float
    inverter_max_w: float | None
    pv_direct_w: float
    # What a sold kWh earns this hour (hub_properties.sale_price_now(), #72).
    sale_price: float | None
    fuse_limit_a: float | None
    fuse_loads_a: tuple[float, float, float]
    start_soc: float
    continue_soc: float
    min_pv_share: float
    priority: str
    max_combined_a: int
    # PwM PV's PV total (W) -- the sun's production now.
    pv_power_w: float = 0.0
    # Issue #199: the tariff fuse (A), for the fast fuse cut, and whether
    # "Charger control" is on (PwMngt writes to the chargers).
    fuse_a: float | None = None
    charger_control: bool = False
    # Issue #202: whether every phase picked can be read -- a paused charge
    # waits while not -- and the battery's grid charge (W), which gives way
    # to an ordered charge (#196).
    fuse_readable: bool = True
    battery_grid_w: float = 0.0
    # Issue #196: the power budget for the ordered charges -- charger id ->
    # (amps, the house phases it is counted on, None = all three). None
    # while the budget isn't in use ("Charger control" off).
    budget: dict[str, tuple[int, tuple[int, ...] | None]] | None = None
    # Issue #200: the grid's average (W, + = import; None: can't be read), why
    # the house battery can't charge a car now (car_battery.BLOCK_*), and
    # whether it can keep a second car out of it (a Growatt with the hold).
    grid_average_w: float | None = None
    battery_blocked: str | None = None
    battery_splits_cars: bool = False
    # Issue #197: Battery nightly target (%), the battery's size and max
    # charge power, whether it can take the sun now (not blocked, not run by
    # a charge or a sale), the surplus over 5 minutes, and whether the
    # battery's plan sells the sun this hour.
    battery_target: float | None = None
    # The SoC (%) that covers the house 17-21 (battery_data).
    evening_reserve: float | None = None
    battery_size_kwh: float | None = None
    battery_max_charge_w: float | None = None
    battery_takes_sun: bool = True
    balance_5_min: float | None = None
    sun_sold: bool = False


@dataclass
class ChargerControl:
    """What PwMngt has decided for one charger -- kept between runs."""

    command: str = COMMAND_STOP
    current_a: int = 0
    phases: int | None = None
    mode: str | None = None
    reason: str = REASON_NO_CAR
    stage: str = STAGE_IDLE
    stage_since: datetime | None = None
    last_phases: int = 3
    priority_repeats: int = 0
    offline_runs: int = 0
    phase_switch_until: datetime | None = None
    phase_lock_until: datetime | None = None
    phase_attempts: int = 0
    phase_attempt_at: datetime | None = None
    car_phases: int | None = None
    wait_since: datetime | None = None
    # When an outside charge ("external") last went from active to paused.
    paused_since: datetime | None = None
    last_adjust: datetime | None = None
    # Issue #194: the orders ("Charge now" / "Charge tonight": km, or full
    # until the car stops), the night a "Charge tonight" is for (the date
    # it ends at 06), and what the running order charges to -- km this
    # session, or full.
    now_km: int | None = None
    now_full: bool = False
    tonight_km: int | None = None
    tonight_full: bool = False
    tonight_night: date | None = None
    # Issue #198: "Full" in the cheapest hours or from midnight (km always
    # get the cheapest), and the hour the charge is to be done by.
    tonight_way: str = WAY_MIDNIGHT
    tonight_end_hour: int = NIGHT_END_HOUR
    # Issue #217 (data/car_orders.py): the car the order is for -- a car id,
    # None for a guest car, "" before the first run -- whether it was placed
    # since that car was plugged in, and the km left of a started one.
    order_car: str | None = ""
    tonight_here: bool = False
    tonight_left_km: int | None = None
    # What was last on a car PwMngt can't read (%), for "Full" in the cheapest
    # hours: unplugging the car ends what the user stated, not the order.
    tonight_soc: float | None = None
    target_km: int | None = None
    target_full: bool = False
    # The night the daily charge is done for (also when "Charge tonight"
    # ran -- it wins over the daily charge, Claus 2026-12-15).
    daily_done_night: date | None = None
    # Whether that was since the car was plugged in (#217).
    daily_done_here: bool = False
    # Whether a car was plugged in at the previous run -- unplugging ends
    # the orders, but an order placed before the car is plugged in waits.
    car_connected: bool = False
    # Issue #202: the operator (Enkel Energi) runs the charger. Kept, so a
    # restart doesn't write to it before its operator can be read.
    operator: bool = False
    # Issue #202: paused for the fuses -- since when, the charge that goes
    # on afterwards, since when there has been room again, and (before a
    # pause) since when the fuse has been over its limit at 6 A.
    fuse_pause_since: datetime | None = None
    fuse_paused_mode: str | None = None
    fuse_room_since: datetime | None = None
    fuse_over_since: datetime | None = None
    # The order a lost charger stopped, or tonight's between two periods of
    # its plan (#198) -- it goes on to the same km.
    offline_mode: str | None = None
    # Issue #198: tonight's order was started but the car hasn't charged
    # yet -- since when, how often it was woken, and until when the charger
    # is off for that.
    wake_since: datetime | None = None
    wake_tries: int = 0
    wake_off_until: datetime | None = None
    # The night's charge has paused for cheaper hours, and the car didn't
    # start by itself after it -- remembered on the car (#198).
    plan_paused: bool = False
    needs_one_period: bool = False
    # The running (or paused) order was replaced by a new one of its kind.
    order_replaced: bool = False
    # The car took no more power -- kept until it charges again or is
    # unplugged: "No demand" is gone seconds later, when the charger is
    # stopped (Claus 2026-12-21). Only shown, nothing is decided from it: a
    # car that doesn't wake up reports "No demand" too.
    car_full: bool = False
    # Issue #235: the car went from charging straight to "No demand" by
    # itself, so it really is full -- kept like car_full, and skips the daily
    # charge. took_power: it has charged since it was last stopped.
    filled_up: bool = False
    took_power: bool = False
    # Issue #229 (data/car_charge_alert.py): what just went wrong with the
    # night's charge, since when the car has taken no power though it had
    # started, and what the user was last told.
    charge_failure: str | None = None
    stalled_since: datetime | None = None
    alert: dict | None = None
    # The car stopped early by what PwMngt has worked out: waiting for its
    # own figure before the user is told.
    alert_wait: dict | None = None
    # Issue #200: "Charge now" uses the house battery (car_battery.WAY_*) down
    # to this SoC. taken: another car has got it since. note: why it ended
    # (REASON_BATTERY_*), for the card until a new order or an unplugging.
    battery_way: str | None = None
    battery_stop_soc: float | None = None
    battery_taken: bool = False
    battery_note: str | None = None
    # The battery is off while another car charges (a Kostal).
    battery_wait_until: datetime | None = None
    # WAY_ADAPT: the most the battery could deliver lately, since when it
    # couldn't deliver even 6 A on 3 phases, and that it went to 1 for that.
    battery_cap_a: int | None = None
    battery_cap_until: datetime | None = None
    battery_short_since: datetime | None = None
    battery_one_phase: bool = False
    # Issue #197: since when the battery has got too little for the evening.
    evening_short_since: datetime | None = None


_DATE_FIELDS = ("tonight_night", "daily_done_night")


def control_to_dict(control: ChargerControl) -> dict:
    """ChargerControl as JSON-safe data, kept over a restart."""
    return {
        key: value.isoformat() if isinstance(value, date) else value
        for key, value in asdict(control).items()
    }


def control_from_dict(data: dict) -> ChargerControl:
    """The ChargerControl from before a restart. The timers are kept as
    times, so a startup or a stop hold still ends 10 minutes after it
    began, however long Home Assistant was down."""
    control = ChargerControl()
    for item in fields(ChargerControl):
        if item.name not in data:
            continue
        value = data[item.name]
        if item.name in _DATE_FIELDS:
            value = date.fromisoformat(value) if isinstance(value, str) else None
        elif item.name.endswith(("_since", "_until", "_at", "last_adjust")):
            value = dt_util.parse_datetime(value) if isinstance(value, str) else None
        setattr(control, item.name, value)
    return control


@dataclass
class Event_:
    """A logbook event from a run."""

    charger_id: str
    message: str


@dataclass
class RunResult:
    controls: dict[str, ChargerControl]
    events: list[Event_] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure calculations.
# ---------------------------------------------------------------------------


def js_round(value: float) -> int:
    """JavaScript's toFixed(0) as Node-RED used it (half rounds up)."""
    return int(math.floor(value + 0.5))


def calc_phases(charger: ChargerInputs, control: ChargerControl) -> int:
    """The phases to calculate with: measured, else the session's
    highest, else the ordered, else the car's from before (#206), else the
    charger's last."""
    return (
        charger.measured_phases
        or charger.session_phases
        or control.phases
        or charger.car_phases_known
        or control.last_phases
    )


def phase_ceiling(charger: ChargerInputs, control: ChargerControl) -> int | None:
    """The most phases the car can charge on: found this session, else
    remembered on the car -- a car known to use 1 phase isn't tried on 3
    at every plug-in (Claus 2026-12-19). None: not known."""
    if charger.session_phases == 3:
        return 3
    return control.car_phases or charger.car_phases_known


def phases_to_remember(charger: ChargerInputs, control: ChargerControl) -> int | None:
    """Issue #206: the phases this session has shown the car can charge on
    -- None while that isn't certain. Charging on 1 phase says nothing on
    its own where the charger switches phases; there it takes 3 measured
    phases, or a ceiling from failed switches."""
    if charger.session_phases == 3:
        return 3
    if can_switch_phases(charger):
        return control.car_phases
    known = charger.car_phases_known
    if charger.session_phases and charger.session_phases > (known or 0):
        return charger.session_phases
    return None


def can_switch_phases(charger: ChargerInputs) -> bool:
    """An Easee may switch between 1 and 3 phases, other chargers may not
    -- not a setting, unlike Node-RED's "faseskift" (Claus 2026-12-15)."""
    return charger.charger_type == _EASEE


def order_start_phases(charger: ChargerInputs, control: ChargerControl) -> int:
    """The phases an ordered charge starts on: a car known to charge on
    more than 1 phase starts there at once. Started on 1 phase and switched
    within a minute, a car may end the charge (Rene's 2026-12-24)."""
    if not can_switch_phases(charger):
        return calc_phases(charger, control)
    return 3 if (phase_ceiling(charger, control) or 1) > 1 else 1


def order_wants_phase_up(charger: ChargerInputs, control: ChargerControl, now: datetime) -> bool:
    """Whether an ordered charge on 1 phase is to go up to 3 now."""
    locked = control.phase_lock_until is not None and now < control.phase_lock_until
    return (
        control.mode in ORDER_MODES
        and can_switch_phases(charger)
        and calc_phases(charger, control) == 1
        and control.phases != 3
        and phase_ceiling(charger, control) != 1
        and not locked
        and not control.battery_one_phase
    )


def minimum_power_w(charger: ChargerInputs, control: ChargerControl) -> float:
    """6 A on one phase with a phase switch, else on the car's phases."""
    phases = 1 if can_switch_phases(charger) else calc_phases(charger, control)
    return phases * MIN_CURRENT_A * VOLTAGE


def price_ok(charger: ChargerInputs, shared: SharedInputs) -> bool:
    if charger.pv_max_price is None:
        return True
    if shared.sale_price is None:
        return False
    return shared.sale_price <= charger.pv_max_price


def solar_blocked(charger: ChargerInputs, shared: SharedInputs) -> str | None:
    """Why the sun isn't for the car this hour (REASON_*), or None."""
    if shared.sun_sold:
        return REASON_SUN_SOLD
    return None if price_ok(charger, shared) else REASON_PRICE


def battery_evening_need_w(shared: SharedInputs) -> float:
    """Issue #197: the W the battery must get from now on to hold what the
    house uses 17-21 by BATTERY_EVENING_HOUR -- never more than Battery nightly
    target, at most what it can take; 0 when it is there, after that hour
    and when something is unknown."""
    if (
        not shared.battery_takes_sun
        or shared.battery_soc is None
        or shared.battery_target is None
        or shared.evening_reserve is None
        or not shared.battery_size_kwh
        or shared.now.hour >= BATTERY_EVENING_HOUR
    ):
        return 0.0
    missing = min(shared.evening_reserve, shared.battery_target) - shared.battery_soc
    if missing <= 0:
        return 0.0
    end = shared.now.replace(hour=BATTERY_EVENING_HOUR, minute=0, second=0, microsecond=0)
    hours = max(end - shared.now, BATTERY_EVENING_MIN_TIME) / timedelta(hours=1)
    need = missing / 100 * shared.battery_size_kwh * 1000 / hours
    return need if shared.battery_max_charge_w is None else min(need, shared.battery_max_charge_w)


def battery_reserve_w(shared: SharedInputs) -> float:
    """Issue #197: the W of sun kept for the house battery -- BATTERY_SHARE by
    the points missing to its target, more when that is too little for the
    evening. Above the target (or with no target known) the last step,
    while the battery charges."""
    if not shared.battery_takes_sun or shared.battery_soc is None:
        return 0.0
    missing = shared.battery_target - shared.battery_soc if shared.battery_target is not None else 0.0
    for above, share in BATTERY_SHARE:
        if missing > above:
            return max(share, battery_evening_need_w(shared))
    return BATTERY_SHARE[-1][1] if (shared.battery_power_w or 0) < BATTERY_CHARGING_W else 0.0


def evening_short(shared: SharedInputs) -> bool:
    """Issue #197: whether what is left of the sun after the cars is too
    little for the battery to cover the evening. Never at "Buffer minimum SoC"
    or above -- the user's choice comes first (Claus 2027-01-01)."""
    if buffer_ok(shared):
        return False
    left = shared.balance_5_min if shared.balance_5_min is not None else shared.balance_30_sec or 0
    return left < battery_evening_need_w(shared)


def outside_charge_on_surplus(
    charger: ChargerInputs, control: ChargerControl, shared: SharedInputs
) -> bool:
    """Whether a charge started outside PwMngt runs on solar surplus.

    The balance alone isn't enough: it is a 30-second average, while the
    charger's power is read live. When Node-RED starts its night charge,
    the balance still holds the samples from before the car, so balance +
    charger power looks like surplus (at Claus's 2026-12-17 00:00:41:
    -2968 W + 4078 W, no sun, battery idle). The sun must also produce at
    least the charger's minimum power."""
    balance_ok = (shared.balance_30_sec or 0) + (charger.power_w or 0) >= 0
    return balance_ok and shared.pv_power_w >= minimum_power_w(charger, control)


def sun_takes_over(charger: ChargerInputs, control: ChargerControl, shared: SharedInputs) -> bool:
    """Whether an ordered charge that ends goes on as a solar charge: the
    surplus without it is enough to start one now."""
    if charger.state not in _ACTIVE_STATES or solar_blocked(charger, shared) is not None:
        return False
    if charger.deferred_until is not None and shared.now < charger.deferred_until:
        return False
    surplus = (shared.balance_30_sec or 0) + (charger.power_w or 0)
    # The sun too, see outside_charge_on_surplus().
    return min(surplus, shared.pv_power_w) >= start_threshold_w(charger, control) + battery_reserve_w(shared)


def pv_share_ok(balance_30_sec: float, charging_w: float, min_share: float) -> bool:
    """The grid's share of the charge is within 100 - min share."""
    if balance_30_sec >= 0:
        return True
    if charging_w <= 0:
        return False
    return 100 - (-balance_30_sec / charging_w) * 100 > min_share


def fuse_limit(
    new_a: float,
    current_a: float,
    shared: SharedInputs,
    reduce: bool = True,
    house_phases: tuple[int, ...] | None = None,
) -> float:
    """Node-RED's tariff fuse check on all three phases: the new current
    is lowered when it would take a phase above fuse x FUSE_FACTOR, and
    further by how much a phase already is above it. Issue #196: only on
    house_phases when the charge is known to load just those."""
    if shared.fuse_limit_a is None:
        return new_a
    limit = shared.fuse_limit_a
    phases = range(3) if house_phases is None else house_phases
    for load in (shared.fuse_loads_a[i] for i in phases):
        total = new_a - current_a + load
        if total > limit:
            new_a -= total - limit
        if reduce and load > limit:
            new_a -= load - limit
    return new_a


def single_current(
    charger: ChargerInputs, control: ChargerControl, shared: SharedInputs
) -> tuple[int, bool]:
    """New current (A) for the only active charger -- Node-RED's first
    branch. Returns (current, PV share ok); 5 = wants to stop / go down,
    17 = wants more phases."""
    phases = calc_phases(charger, control)
    set_a = charger.current_a or 0
    computed_w = set_a * phases * VOLTAGE
    measured_w = charger.power_w or 0
    charging_w = min(measured_w, computed_w)
    balance30 = shared.balance_30_sec or 0
    balance = balance30 + charging_w
    if shared.inverter_max_w is not None and balance >= shared.inverter_max_w:
        balance = shared.inverter_max_w
    share_ok = pv_share_ok(balance30, charging_w, shared.min_pv_share)

    battery = shared.battery_power_w or 0
    reserve = battery_reserve_w(shared)
    # Also while the battery idles: the car may be taking all of its sun.
    if reserve > 0 and battery < BATTERY_DISCHARGING_W:
        if set_a != MIN_CURRENT_A or balance30 >= reserve:
            balance -= reserve
        elif 0 <= balance30 < reserve:
            balance = charging_w
    elif battery >= BATTERY_DISCHARGING_W:
        balance -= shared.grid_import_w
        minimum = minimum_power_w(charger, control)
        if balance <= minimum and balance30 >= 0:
            balance = minimum

    new_a: float = js_round(balance / (phases * VOLTAGE))
    if balance30 >= 0 and new_a < MIN_CURRENT_A:
        new_a = MIN_CURRENT_A
    new_a = fuse_limit(new_a, set_a, shared)
    return _clamp_request(new_a), share_ok


def pair_currents(
    prio: tuple[ChargerInputs, ChargerControl],
    other: tuple[ChargerInputs, ChargerControl],
    shared: SharedInputs,
) -> tuple[int, int, bool]:
    """New currents (A) when both chargers are active -- Node-RED's second
    branch: the prioritized charger gets what is left after the other's
    minimum, the other the rest."""
    p, p_ctl = prio
    o, o_ctl = other
    p_phases = calc_phases(p, p_ctl)
    o_phases = calc_phases(o, o_ctl)
    p_set = p.current_a or 0
    o_set = o.current_a or 0
    balance30 = shared.balance_30_sec or 0
    measured = (p.power_w or 0) + (o.power_w or 0)
    balance = balance30 + measured
    if shared.inverter_max_w is not None:
        if measured > shared.inverter_max_w or balance >= shared.inverter_max_w:
            balance = shared.inverter_max_w
    computed = p_set * p_phases * VOLTAGE + o_set * o_phases * VOLTAGE
    share_ok = pv_share_ok(balance30, computed, shared.min_pv_share)

    def split(available: float) -> tuple[int, int]:
        p_new: float = js_round((available - minimum_power_w(o, o_ctl)) / (p_phases * VOLTAGE))
        if p_ctl.mode in ORDER_MODES:
            # A charge the user ordered gets "Charger max load" (Node-RED's
            # "max ampere manuel ladning").
            p_new = order_max_a(p, p_ctl)
        elif shared.inverter_max_w is not None:
            # The inverter's headroom is for solar charging -- an ordered
            # charge may take the rest from the grid (Claus 2026-12-18).
            headroom = shared.inverter_max_w - shared.pv_direct_w
            if headroom < HEADROOM_HOLD_W and p_new > p_set:
                p_new = p_set
            if headroom < HEADROOM_LOWER_W and p_new >= MIN_CURRENT_A + 1:
                p_new -= 1
        if p_new < MIN_CURRENT_A and available / (p_phases * VOLTAGE) >= MIN_CURRENT_A:
            p_new = js_round(available / (p_phases * VOLTAGE))
        p_new = _clamp_pair(p_new, prioritized=True)
        o_new = _clamp_pair(
            order_max_a(o, o_ctl)
            if o_ctl.mode in ORDER_MODES
            else js_round((available - p_new * p_phases * VOLTAGE) / (o_phases * VOLTAGE)),
            prioritized=False,
        )
        return p_new, o_new

    # Issue #197: the battery's share first. It only lowers a charge to 6 A;
    # below that is for the sun (here) and the evening (evening_short()).
    p_all, o_all = split(balance)
    p_new, o_new = split(balance - battery_reserve_w(shared))
    if p_new < MIN_CURRENT_A <= p_all:
        p_new = MIN_CURRENT_A
    if o_new < MIN_CURRENT_A <= o_all:
        o_new = MIN_CURRENT_A

    if p_new >= MIN_CURRENT_A and o_new >= MIN_CURRENT_A and p_new + o_new > shared.max_combined_a:
        split = COMBINED_SPLIT.get(shared.max_combined_a)
        if split is not None:
            p_new, o_new = split

    p_new = budget_limit(p, p_ctl, fuse_limit(p_new, p_set, shared, house_phases=_budget_phases(p, p_ctl, shared)), shared)
    o_new = budget_limit(
        o, o_ctl, fuse_limit(o_new, o_set, shared, reduce=False, house_phases=_budget_phases(o, o_ctl, shared)), shared
    )
    # Two ordered charges would else stay on 1 phase each -- maybe the same
    # house phase -- until one of them is done (Claus's night 2026-12-24).
    if order_wants_phase_up(p, p_ctl, shared.now):
        p_new = CHARGER_MAX_CURRENT_A + 1
    if order_wants_phase_up(o, o_ctl, shared.now):
        o_new = CHARGER_MAX_CURRENT_A + 1
    return int(p_new), int(o_new), share_ok


def _budget_phases(charger: ChargerInputs, control: ChargerControl, shared: SharedInputs) -> tuple[int, ...] | None:
    """Issue #196: the house phases an ordered charge is counted on."""
    if control.mode not in ORDER_MODES or not shared.budget or charger.charger_id not in shared.budget:
        return None
    return shared.budget[charger.charger_id][1]


def budget_limit(charger: ChargerInputs, control: ChargerControl, new_a: float, shared: SharedInputs) -> float:
    """Issue #196: an ordered charge gets at most its share of the power
    budget -- a phase-up request (17) passes."""
    if control.mode not in ORDER_MODES or not shared.budget or charger.charger_id not in shared.budget:
        return new_a
    if new_a == CHARGER_MAX_CURRENT_A + 1:
        return new_a
    return min(new_a, shared.budget[charger.charger_id][0])


def _clamp_request(new_a: float) -> int:
    """Below 6 A -> 5 (stop or phase down), 18 or more -> 17 (phase up)."""
    if new_a < MIN_CURRENT_A:
        return MIN_CURRENT_A - 1
    if new_a >= CHARGER_MAX_CURRENT_A + 2:
        return CHARGER_MAX_CURRENT_A + 1
    return int(new_a)


def _clamp_pair(new_a: float, prioritized: bool) -> int:
    if new_a >= CHARGER_MAX_CURRENT_A + 2:
        return CHARGER_MAX_CURRENT_A + 1
    if new_a < MIN_CURRENT_A:
        return MIN_CURRENT_A - 1
    if prioritized and new_a == CHARGER_MAX_CURRENT_A + 1:
        return CHARGER_MAX_CURRENT_A
    return int(new_a)


def buffer_ok(shared: SharedInputs) -> bool:
    """The house battery is at the continue buffer and above its min SoC."""
    soc = shared.battery_soc or 0
    return soc >= shared.continue_soc and soc > shared.battery_min_soc


def start_threshold_w(charger: ChargerInputs, control: ChargerControl) -> float:
    phases = 1 if can_switch_phases(charger) else calc_phases(charger, control)
    return phases * START_W_PER_PHASE


def start_reason(
    charger: ChargerInputs,
    control: ChargerControl,
    other: tuple[ChargerInputs, ChargerControl] | None,
    shared: SharedInputs,
) -> str | None:
    """REASON_START_* when the charger may start a solar charge, else
    None -- with control.priority_repeats counted up while the priority
    keeps it waiting (set reason via waiting_reason())."""
    if solar_blocked(charger, shared) is not None:
        return None
    reserve = battery_reserve_w(shared)
    threshold = start_threshold_w(charger, control) + reserve
    balance15 = shared.balance_15_min or 0
    with_chargers = shared.balance_15_min_with_chargers or 0
    prioritized = shared.priority == charger.charger_id

    # Path 1: the per-phase triggers -> "Parametre" (no battery check, any
    # time of day).
    if other is None:
        if balance15 >= threshold:
            return REASON_START_SURPLUS
    else:
        o, o_ctl = other
        other_starting = o_ctl.stage == STAGE_STARTUP
        if balance15 >= threshold:
            if prioritized:
                return REASON_START_SURPLUS
            if o.state in _ACTIVE_STATES and not other_starting:
                return REASON_START_SURPLUS
            control.priority_repeats += 1
            if control.priority_repeats >= PRIORITY_REPEATS and (
                o.state in _PRIORITY_FREE_STATES
                or (o.state == STATE_NO_DEMAND and not other_starting)
            ):
                return REASON_START_SURPLUS
        if (
            prioritized
            and o.state == STATE_ACTIVE_SOLAR
            and not other_starting
            and with_chargers >= threshold
        ):
            return REASON_START_SURPLUS

    # Path 2: >= 100 W in 06-20 -> "Ladeboks X parameter check".
    if DAY_START_HOUR <= shared.now.hour < DAY_END_HOUR:
        surplus = balance15 if other is None else with_chargers
        if surplus >= START_CHECK_MIN_W:
            minimum = minimum_power_w(charger, control)
            needed = shared.min_pv_share / 100 * minimum * START_CHECK_MARGIN
            if (shared.battery_soc or 0) >= shared.start_soc and surplus >= needed:
                return REASON_START_BATTERY_FULL
            if other is not None:
                o, o_ctl = other
                if (
                    o_ctl.command == COMMAND_CHARGE
                    and o_ctl.stage == STAGE_RUNNING
                    and surplus > minimum + minimum_power_w(o, o_ctl) + reserve
                ):
                    return REASON_START_SURPLUS
    return None


def after_request(
    request: int,
    charger: ChargerInputs,
    control: ChargerControl,
    shared: SharedInputs,
    share_ok: bool,
) -> tuple[int, str]:
    """Node-RED's handling of 5 (stop / phase down) and 17 (phase up) --
    returns (decision, reason): 0 stop, 5 phase down, 17 phase up, else
    the current."""
    now = shared.now
    phases = calc_phases(charger, control)
    # The step down to 6 A and to 1 phase is judged from what PwMngt last
    # decided, not from the charger: the command is a shadow that never
    # reaches it, so the charger keeps Node-RED's (or its own) current and
    # phases -- a solar charge PwMngt follows would step down to 6 A
    # forever and never stop (Claus 2026-12-17: Node-RED's night charge
    # held "charge" all night after the car was full).
    set_a = control.current_a or charger.current_a or 0
    decided_phases = control.phases or phases
    if request > MIN_CURRENT_A - 1:
        control.wait_since = None
    if request == MIN_CURRENT_A - 1:
        if shared.pv_big_shifts >= UNSTABLE_SUN_SHIFTS:
            wait = timedelta(minutes=60 / shared.pv_big_shifts)
            if control.wait_since is None:
                control.wait_since = now
            if now - control.wait_since < wait:
                return MIN_CURRENT_A, REASON_UNSTABLE_SUN
        control.wait_since = None
        if set_a != MIN_CURRENT_A:
            return MIN_CURRENT_A, REASON_SURPLUS
        if can_switch_phases(charger) and decided_phases != 1:
            return MIN_CURRENT_A - 1, REASON_PHASE_DOWN
        if control.stage == STAGE_STARTUP:
            return MIN_CURRENT_A, REASON_STARTUP
        if buffer_ok(shared) and share_ok:
            return MIN_CURRENT_A, REASON_SURPLUS
        return 0, REASON_PV_SHARE_LOW if buffer_ok(shared) else REASON_BUFFER_LOW
    if request == CHARGER_MAX_CURRENT_A + 1:
        locked = control.phase_lock_until is not None and now < control.phase_lock_until
        ceiling = phase_ceiling(charger, control)
        ceiling_reached = ceiling is not None and ceiling <= phases
        if (
            phases == 1
            and control.phases != 3
            and can_switch_phases(charger)
            and not locked
            and not ceiling_reached
        ):
            return request, REASON_PHASE_UP
        return CHARGER_MAX_CURRENT_A, REASON_SURPLUS
    return request, REASON_SURPLUS


def night_of(now: datetime) -> date:
    """The night an order placed now is for -- the date that night ends
    at 06: today before 06, else tomorrow."""
    if now.hour < NIGHT_END_HOUR:
        return now.date()
    return now.date() + timedelta(days=1)


def in_night(now: datetime) -> bool:
    return now.hour < NIGHT_END_HOUR


def period_ok(now: datetime, every_day: bool) -> bool:
    """Node-RED's "Check periode" during the night window."""
    if every_day:
        return True
    weekday = now.weekday()
    return weekday in _WEEKDAY_NIGHTS or (weekday == _FRIDAY and now.hour <= NIGHT_END_HOUR)


def daily_tonight(now: datetime, every_day: bool) -> bool:
    """Whether "Charge period" lets the daily charge run in the coming
    night (the running one before 06) -- for the card, so it doesn't
    promise a charge on a weekend night."""
    midnight = datetime.combine(night_of(now), datetime.min.time(), tzinfo=now.tzinfo)
    return period_ok(midnight, every_day)


def daily_off(control: ChargerControl, now: datetime) -> str | None:
    """Why the daily charge doesn't run (any more) in the coming or running
    night, for the card: DAILY_OFF_ORDER -- "Charge tonight" runs instead
    (Claus 2026-12-21) -- or DAILY_OFF_DONE."""
    if has_tonight_order(control) and control.tonight_night == night_of(now):
        return DAILY_OFF_ORDER
    return DAILY_OFF_DONE if control.daily_done_night == night_of(now) else None


_ORDER_MODE = {WHEN_NOW: MODE_MANUAL, WHEN_TONIGHT: MODE_TONIGHT}


def has_now_order(control: ChargerControl) -> bool:
    return control.now_km is not None or control.now_full


def has_tonight_order(control: ChargerControl) -> bool:
    return control.tonight_km is not None or control.tonight_full


def tonight_active(control: ChargerControl, now: datetime) -> bool:
    """Whether "Charge tonight" may run now: from midnight to its end hour,
    which the user can set later (or earlier) than 06 (#198)."""
    return (
        has_tonight_order(control)
        and control.tonight_night == now.date()
        and now.hour < control.tonight_end_hour
    )


def planned_night(control: ChargerControl, now: datetime) -> date:
    """The night the plan is for -- the running one also after 06, while
    its order may still run."""
    return now.date() if tonight_active(control, now) else night_of(now)


def set_battery(control: ChargerControl, way: str | None, stop_soc: float | None = None) -> None:
    """Issue #200: "Charge now" uses the house battery from now, or (way None)
    not any more. The km ordered and charged are untouched."""
    control.battery_way = way
    control.battery_stop_soc = stop_soc if way is not None else None
    control.battery_taken = False
    control.battery_wait_until = None
    control.battery_cap_a = None
    control.battery_cap_until = None
    control.battery_short_since = None
    control.battery_one_phase = False


def change_battery(control: ChargerControl, way: str | None, stop_soc: float | None = None) -> None:
    """Issue #200: the user changed it while "Charge now" runs or waits."""
    set_battery(control, way, stop_soc)
    control.battery_note = None
    if control.mode == MODE_MANUAL:
        control.last_adjust = None


def battery_end(control: ChargerControl, shared: SharedInputs) -> str | None:
    """Issue #200: why the battery stops charging the car now, or None."""
    if control.battery_taken:
        return REASON_BATTERY_TAKEN
    if shared.battery_blocked == car_battery.BLOCK_GRID_CHARGE:
        return REASON_BATTERY_GRID_CHARGE
    if shared.battery_blocked in (car_battery.BLOCK_MANUAL_MODE, car_battery.BLOCK_OFF_GRID) or not shared.charger_control:
        return REASON_BATTERY_UNAVAILABLE
    if shared.battery_soc is not None and shared.battery_soc <= (control.battery_stop_soc or 0):
        return REASON_BATTERY_SOC
    return None


def battery_waits(control: ChargerControl, now: datetime) -> bool:
    """Issue #200: another car has the battery locked (a Kostal)."""
    return (
        control.battery_way is not None
        and control.battery_wait_until is not None
        and now < control.battery_wait_until
    )


def battery_feeds(control: ChargerControl, now: datetime) -> bool:
    """Issue #200: the battery charges this charger's car now."""
    return (
        control.battery_way is not None
        and control.command == COMMAND_CHARGE
        and control.mode == MODE_MANUAL
        and not battery_waits(control, now)
    )


def order_reason(control: ChargerControl, now: datetime) -> str:
    if battery_feeds(control, now):
        return _BATTERY_REASONS[control.battery_way]
    return _ORDER_REASONS[control.mode]


def other_cars_grid_w(
    cid: str, chargers: dict[str, ChargerInputs], ctl: dict[str, ChargerControl]
) -> float:
    """Issue #200: what the other cars draw besides solar charging -- the
    battery doesn't cover them."""
    return sum(
        charger.power_w or 0.0
        for other, charger in chargers.items()
        if other != cid
        and charger.installed
        and ctl[other].mode != MODE_PV
        and (charger.power_w or 0.0) >= _OTHER_CAR_W
    )


def place_order(
    control: ChargerControl,
    when: str,
    km: int | None,
    full: bool,
    now: datetime,
    way: str = WAY_MIDNIGHT,
    end_hour: int = NIGHT_END_HOUR,
    battery_way: str | None = None,
    battery_stop_soc: float | None = None,
) -> None:
    """Issue #194: a new "Charge now" / "Charge tonight" replaces the
    previous one of the same kind -- also while it charges: the new km
    count from now (Claus 2026-12-18)."""
    control.order_replaced |= _ORDER_MODE[when] in (control.mode, control.fuse_paused_mode)
    if control.offline_mode == _ORDER_MODE[when]:
        control.offline_mode = None
    if when == WHEN_NOW:
        control.now_km, control.now_full = (None, True) if full else (km, False)
        change_battery(control, battery_way, battery_stop_soc)
    else:
        # "Full" from midnight just runs until the car is full. An end hour
        # that has passed means the next night.
        if full and way != WAY_CHEAPEST:
            end_hour = NIGHT_END_HOUR
        latest = end_hour if tonight_active(control, now) else min(end_hour, NIGHT_END_HOUR)
        control.tonight_night = now.date() if now.hour < latest else now.date() + timedelta(days=1)
        control.tonight_km, control.tonight_full = (None, True) if full else (km, False)
        control.tonight_way = way if full else WAY_MIDNIGHT
        control.tonight_end_hour = end_hour
        control.tonight_here = True
        control.tonight_left_km = None
        control.tonight_soc = None


def clear_order(control: ChargerControl, when: str) -> None:
    if control.offline_mode == _ORDER_MODE[when]:
        control.offline_mode = None
    if when == WHEN_NOW:
        control.now_km, control.now_full = None, False
        set_battery(control, None)
    else:
        control.tonight_km, control.tonight_full = None, False
        control.tonight_night = None
        control.tonight_way = WAY_MIDNIGHT
        control.tonight_end_hour = NIGHT_END_HOUR
        control.tonight_here = False
        control.tonight_left_km = None
        control.tonight_soc = None
        control.plan_paused = False
        clear_wake(control)


def unplug_order(control: ChargerControl) -> None:
    """Issue #217: "Charge tonight" is kept for the car when it is unplugged
    -- the km still missing, when it had started. A guest car's isn't: the
    next guest may be another car."""
    left = control.tonight_left_km
    control.daily_done_here = False
    if not control.order_car or (left is not None and left <= 0):
        clear_order(control, WHEN_TONIGHT)
        return
    if not has_tonight_order(control):
        return
    if left is not None:
        control.tonight_km = left
    if control.offline_mode == MODE_TONIGHT:
        control.offline_mode = None
    control.tonight_here = False
    control.tonight_left_km = None
    control.plan_paused = False
    clear_wake(control)


def tonight_kept(control: ChargerControl) -> bool:
    """Issue #217: "Charge tonight" was kept when its car was unplugged, or
    came with the car -- not placed at this charger since."""
    return has_tonight_order(control) and not control.tonight_here


def note_tonight_left(charger: ChargerInputs, control: ChargerControl) -> None:
    """Issue #217: how many km a started "Charge tonight" still needs."""
    mode = control.mode if control.mode in ORDER_MODES else control.fuse_paused_mode or control.offline_mode
    if mode == MODE_TONIGHT and control.target_km is not None and charger.km_charged is not None:
        control.tonight_left_km = max(control.target_km - charger.km_charged, 0)


def clear_wake(control: ChargerControl) -> None:
    control.wake_since = None
    control.wake_tries = 0
    control.wake_off_until = None


def daily_missing(charger: ChargerInputs) -> tuple[int | None, bool]:
    """Node-RED's "mangler": the daily charge limit minus the km charged
    this session -- (km, full); (None, False) when nothing is missing."""
    if charger.daily_full:
        return None, True
    if charger.daily_km is None:
        return None, False
    missing = charger.daily_km - (charger.km_charged or 0)
    return (missing, False) if missing > 0 else (None, False)


def wanted_order(
    charger: ChargerInputs, control: ChargerControl, now: datetime
) -> tuple[str, int | None, bool] | None:
    """The order that should charge now -- (mode, km, full): "Charge now"
    first, then "Charge tonight" for this night until its end hour, then the
    daily charge in its period between midnight and 06."""
    if has_now_order(control):
        if control.battery_way == car_battery.WAY_ADAPT and battery_waits(control, now):
            return None
        return MODE_MANUAL, control.now_km, control.now_full
    if tonight_active(control, now):
        if charger.night_hold:
            return None
        return MODE_TONIGHT, control.tonight_km, control.tonight_full
    if not in_night(now):
        return None
    if (
        control.daily_done_night != now.date()
        and not charger.skip_tonight
        and period_ok(now, charger.every_day)
        and not charger.night_hold
        and not charger.daily_car_full
    ):
        km, full = daily_missing(charger)
        if km is not None or full:
            return MODE_DAILY, km, full
    return None


def order_target(
    charger: ChargerInputs, mode: str, km: int | None, full: bool
) -> tuple[int | None, bool]:
    """What an order charges to: (km this session, full)."""
    if full:
        return None, True
    if mode == MODE_DAILY:
        # The daily limit counts this session's km (Node-RED's "mangler").
        return charger.daily_km, False
    return (charger.km_charged or 0) + (km or 0), False


def clear_fuse_pause(control: ChargerControl) -> None:
    control.fuse_pause_since = None
    control.fuse_paused_mode = None
    control.fuse_room_since = None
    control.fuse_over_since = None


def _paused_order_reset(control: ChargerControl) -> bool:
    """The order behind a paused charge was cancelled."""
    if control.fuse_paused_mode == MODE_MANUAL:
        return not has_now_order(control)
    return control.fuse_paused_mode == MODE_TONIGHT and not has_tonight_order(control)


def is_charging(charger: ChargerInputs) -> bool:
    """The car takes power now."""
    return charger.state in _ACTIVE_STATES and (charger.power_w or 0) >= _CHARGING_AGAIN_W


def note_failure(charger: ChargerInputs, control: ChargerControl, now: datetime) -> None:
    """Issue #229: the night's charge runs, but the car has stopped by
    itself. One that never started is wake_car()'s."""
    if charger.state == STATE_NO_DEMAND:
        control.charge_failure = control.charge_failure or FAILURE_STOPPED_EARLY
    if charger.state not in _IDLE_STATES or control.wake_tries > WAKE_MAX:
        control.stalled_since = None
    elif control.stalled_since is None:
        control.stalled_since = now
    elif now - control.stalled_since >= STALLED_AFTER:
        control.charge_failure = control.charge_failure or FAILURE_STOPPED_EARLY


def note_car_full(charger: ChargerInputs, control: ChargerControl) -> None:
    """Remember that the car is full: for the card (car_full), and for the
    daily charge when it is certain (filled_up)."""
    if charger.state == STATE_NO_DEMAND:
        control.car_full = True
        # Not when PwMngt has just stopped it: then the car didn't.
        if control.took_power and control.command == COMMAND_CHARGE:
            control.filled_up = True
        control.took_power = False
    elif charger.state == STATE_NO_CAR or is_charging(charger):
        control.car_full = False
        control.filled_up = False
        control.took_power = charger.state != STATE_NO_CAR
    elif charger.state in _IDLE_STATES:
        control.took_power = False


def operator_phases(charger: ChargerInputs, control: ChargerControl) -> int:
    """Issue #202: the phases an operator's charge draws on. Until they are
    measured (about a minute) the charger's last ones may be another car's,
    so at least as many as the power needs: 9.6 kW counted on 1 phase is
    42 A and paused the other charger for nothing (Claus 2026-12-21)."""
    measured = charger.measured_phases or charger.session_phases
    if measured:
        return measured
    amps = (charger.power_w or 0) / VOLTAGE
    needed = math.ceil(amps / (CHARGER_MAX_CURRENT_A * _PHASE_POWER_TOLERANCE))
    return min(max(calc_phases(charger, control), needed), 3)


def combined_room_a(
    chargers: dict[str, ChargerInputs], ctl: dict[str, ChargerControl], shared: SharedInputs
) -> int | None:
    """Issue #202: what is left of "Chargers max load (Combined)" next to a
    charge its operator runs -- None when no such charge draws power."""
    drawn = 0.0
    for cid, charger in chargers.items():
        if charger.installed and ctl[cid].operator and charger.state in _ACTIVE_STATES:
            drawn += (charger.power_w or 0) / (VOLTAGE * operator_phases(charger, ctl[cid]))
    if drawn < 1:
        return None
    return max(shared.max_combined_a - js_round(drawn), 0)


def fuse_room(
    charger: ChargerInputs,
    control: ChargerControl,
    shared: SharedInputs,
    combined_a: int | None,
    factor: float,
) -> bool:
    """Issue #202: whether a stopped charge can run at 6 A with every phase
    it may load below fuse x factor, and within the combined maximum."""
    if combined_a is not None and combined_a < MIN_CURRENT_A:
        return False
    if not shared.fuse_a:
        return True
    if not shared.fuse_readable:
        return False
    battery_a = amps_per_phase(shared.battery_grid_w)
    return all(
        shared.fuse_loads_a[i] - battery_a + MIN_CURRENT_A <= shared.fuse_a * factor
        for i in _fuse_phases(charger, control)
    )


def order_max_a(charger: ChargerInputs, control: ChargerControl) -> int:
    """The most an ordered charge may take: "Charger max load" -- but not
    while the charge follows the house battery (issue #200): PwMngt sets the
    current then, and the EV card has the selector greyed out."""
    if control.battery_way == car_battery.WAY_ADAPT and has_now_order(control):
        return CHARGER_MAX_CURRENT_A
    return charger.manual_max_a


def order_request(charger: ChargerInputs, control: ChargerControl, shared: SharedInputs) -> int:
    """A charge the user ordered: "Charger max load", within the fuse --
    17 (3 phases) first when the car charges on 1 phase and the charger
    may switch (Node-RED's manual branch). A car that only uses 1 phase
    gets the fuse's and the budget's limit like any other charge."""
    if order_wants_phase_up(charger, control, shared.now):
        return CHARGER_MAX_CURRENT_A + 1
    limited = fuse_limit(
        order_max_a(charger, control), charger.current_a or 0, shared, house_phases=_budget_phases(charger, control, shared)
    )
    return int(budget_limit(charger, control, limited, shared))


def adapt_request(
    charger: ChargerInputs, control: ChargerControl, shared: SharedInputs, others_w: float
) -> int:
    """Issue #200, WAY_ADAPT: the current (A) the house battery can deliver,
    found from what is still bought: down by the import, up a step while
    there is none. Nothing needs to know the battery's max power, and the
    house (first) and the sun count by themselves. 5 = go down to 1 phase.
    others_w: the other cars' grid power, which isn't this charge's."""
    now = shared.now
    limit = order_request(charger, control, shared)
    if limit == CHARGER_MAX_CURRENT_A + 1:
        return limit
    current = max(control.current_a, MIN_CURRENT_A)
    if shared.grid_average_w is None:
        return min(current, limit)
    phases = calc_phases(charger, control)
    watts_per_a = phases * VOLTAGE
    bought = shared.grid_average_w - others_w
    if bought < ADAPT_ROOM_W:
        control.battery_short_since = None
        current += math.ceil(ADAPT_STEP_W / watts_per_a)
        if control.battery_cap_until is not None and now < control.battery_cap_until:
            current = min(current, control.battery_cap_a or current)
        return min(current, limit)
    if bought <= ADAPT_IMPORT_W:
        control.battery_short_since = None
        return min(current, limit)
    delivers = (shared.battery_power_w or 0) >= ADAPT_BATTERY_W
    if current == MIN_CURRENT_A:
        if not (delivers and phases > 1 and can_switch_phases(charger)):
            control.battery_short_since = None
        elif control.battery_short_since is None:
            control.battery_short_since = now
        elif now - control.battery_short_since >= ADAPT_SHORT_FOR:
            control.battery_short_since = None
            control.battery_one_phase = True
            return MIN_CURRENT_A - 1
    # A car that takes less than it may is turned down from what it takes.
    if charger.draw_a is not None and charger.draw_a >= MIN_CURRENT_A - 1:
        current = min(current, math.ceil(charger.draw_a))
    current = max(current - math.ceil((bought - ADAPT_ROOM_W) / watts_per_a), MIN_CURRENT_A)
    if delivers:
        control.battery_cap_a = current
        control.battery_cap_until = now + ADAPT_CAP_FOR
    return min(current, limit)


# ---------------------------------------------------------------------------
# One run for all chargers.
# ---------------------------------------------------------------------------


def run(
    chargers: dict[str, ChargerInputs],
    controls: dict[str, ChargerControl],
    shared: SharedInputs,
) -> RunResult:
    """Decide every charger's command from the readings and the previous
    decisions."""
    now = shared.now
    result = RunResult({cid: replace(ctl) for cid, ctl in controls.items()})
    ctl = result.controls
    events = result.events
    for cid, charger in chargers.items():
        if charger.operator_controlled is not None:
            ctl[cid].operator = charger.installed and charger.operator_controlled
    installed = [cid for cid, c in chargers.items() if c.installed and not ctl[cid].operator]

    def log(cid: str, message: str) -> None:
        events.append(Event_(cid, message))

    def stop(cid: str, reason: str, stage: str = STAGE_STOPPED) -> None:
        control = ctl[cid]
        if control.command == COMMAND_CHARGE:
            log(cid, f"stop ({reason})")
        control.command = COMMAND_STOP
        control.current_a = 0
        control.mode = None
        control.reason = reason
        control.wait_since = None
        if control.stage != stage:
            control.stage = stage
            control.stage_since = now

    def finish(cid: str, reason: str, charger: ChargerInputs | None = None) -> None:
        """Issue #194: an ordered charge is done (or reset) -- its order
        goes, and "Charge tonight" also ends the daily charge for the
        night. With charger, it goes on as a solar charge when there is
        enough surplus."""
        control = ctl[cid]
        if control.mode == MODE_MANUAL:
            clear_order(control, WHEN_NOW)
        elif control.mode == MODE_TONIGHT:
            clear_order(control, WHEN_TONIGHT)
            control.daily_done_night = now.date()
        elif control.mode == MODE_DAILY:
            control.daily_done_night = now.date()
            control.plan_paused = False
            clear_wake(control)
        control.target_km = None
        control.target_full = False
        if charger is not None and sun_takes_over(charger, control, shared):
            log(cid, f"{control.mode} done ({reason}), goes on with solar")
            control.mode = MODE_PV
            control.reason = REASON_SURPLUS
            control.stage = STAGE_RUNNING
            control.stage_since = now
            control.last_adjust = None
            control.wait_since = None
            active.append(cid)
            return
        stop(cid, reason)

    def pause(cid: str) -> None:
        """Issue #202: stop for the fuses -- the order and what it charges
        to are kept."""
        control = ctl[cid]
        control.fuse_paused_mode = control.mode
        control.fuse_pause_since = now
        control.fuse_room_since = None
        control.fuse_over_since = None
        stop(cid, REASON_FUSE_PAUSED, STAGE_IDLE)

    def start_order(
        cid: str, charger: ChargerInputs, mode: str, km: int | None, full: bool, resume: bool = False
    ) -> None:
        control = ctl[cid]
        # A charge already running (solar, or started outside PwMngt) is
        # taken over as it is, not started again at 6 A on 1 phase.
        takeover = charger.state in _ACTIVE_STATES
        if takeover:
            following = control.command == COMMAND_CHARGE
            running_a = control.current_a if following else int(charger.current_a or 0)
            control.current_a = max(min(running_a, order_max_a(charger, control)), MIN_CURRENT_A)
            control.phases = (control.phases if following else None) or calc_phases(charger, control)
        else:
            control.current_a = MIN_CURRENT_A
            control.phases = order_start_phases(charger, control)
            if control.phases == 3 and can_switch_phases(charger):
                # Checked like a phase-up: does the car use them?
                control.phase_attempts += 1
                control.phase_attempt_at = now
        control.command = COMMAND_CHARGE
        control.mode = mode
        control.offline_mode = None
        if not resume:
            control.target_km, control.target_full = order_target(charger, mode, km, full)
        control.stage = STAGE_RUNNING if takeover else STAGE_STARTUP
        control.stage_since = now
        control.reason = order_reason(control, now)
        control.last_adjust = None if takeover else now
        control.wait_since = None
        if control.wake_off_until is None:
            control.wake_tries = 0
        control.wake_off_until = None
        watched = mode in PLANNED_MODES and shared.charger_control and not takeover
        control.wake_since = now if watched else None
        control.stalled_since = None
        amount = "full" if control.target_full else f"{km} km" if not resume else f"to {control.target_km} km"
        log(cid, f"{'resume' if resume else 'start'} {mode} ({amount}), {control.phases} phase(s)")

    def wake_car(cid: str, charger: ChargerInputs) -> bool:
        """Issue #198: watch that the night's charge gets going. True when
        the charger was switched off to wake the car, or the car still has
        time to start."""
        control = ctl[cid]
        if charger.state in _ACTIVE_STATES and (charger.power_w or 0) >= _CHARGING_AGAIN_W:
            if control.plan_paused and control.wake_tries:
                control.needs_one_period = True
            clear_wake(control)
            return False
        if control.wake_since is None:
            return False
        if now - control.wake_since < WAKE_AFTER:
            return True
        control.wake_since = None
        if control.wake_tries >= WAKE_MAX:
            control.wake_tries += 1
            control.charge_failure = FAILURE_NOT_STARTING
            # "No demand" is a full car, not one that sleeps.
            if control.plan_paused and charger.state != STATE_NO_DEMAND:
                control.needs_one_period = True
            log(cid, "the car still doesn't charge -- the charger stays on")
            return False
        control.wake_tries += 1
        control.offline_mode = control.mode
        log(cid, f"the car doesn't charge, switching off and on ({control.wake_tries}/{WAKE_MAX})")
        stop(cid, REASON_WAKING, STAGE_IDLE)
        control.wake_off_until = now + WAKE_OFF_FOR
        return True

    combined_a = combined_room_a(chargers, ctl, shared)

    # Pass 1: no car, not installed, orders, deferral, price, stop hold,
    # phase attempts.
    active: list[str] = []
    for cid, charger in chargers.items():
        control = ctl[cid]
        if not charger.installed:
            stop(cid, REASON_NOT_INSTALLED, STAGE_IDLE)
            continue
        note_car_full(charger, control)
        if control.operator:
            _watch_operator(charger, control, now)
            continue
        charging = control.command == COMMAND_CHARGE
        # Issue #194: "Charge tonight" that hasn't started by 06 is dropped
        # -- or at the end hour chosen for it (#198).
        if (
            control.tonight_night is not None
            and now.date() >= control.tonight_night
            and not tonight_active(control, now)
            and not (charging and control.mode == MODE_TONIGHT)
            and control.fuse_paused_mode != MODE_TONIGHT
        ):
            clear_order(control, WHEN_TONIGHT)
        if charger.state == STATE_NO_CAR:
            # Issue #194: unplugging ends "Charge now" -- "Charge tonight"
            # is the car's (#217).
            if control.car_connected:
                clear_order(control, WHEN_NOW)
                unplug_order(control)
                control.battery_note = None
            control.car_connected = False
            control.plan_paused = False
            clear_fuse_pause(control)
            control.target_km = None
            control.target_full = False
            if control.mode == MODE_EXTERNAL:
                control.command = COMMAND_STOP
                control.mode = None
            if control.command == COMMAND_CHARGE or control.stage != STAGE_IDLE:
                stop(cid, REASON_NO_CAR, STAGE_IDLE)
            control.reason = REASON_NO_CAR
            control.phases = None
            control.car_phases = None
            control.phase_attempts = 0
            control.phase_attempt_at = None
            control.priority_repeats = 0
            continue
        if charger.state is not None:
            control.car_connected = True
            note_tonight_left(charger, control)
        if charger.measured_phases:
            control.last_phases = charger.measured_phases
        if control.stage == STAGE_STOPPED and control.stage_since and now - control.stage_since >= STOP_HOLD:
            control.stage = STAGE_IDLE
            control.stage_since = now
        if control.stage == STAGE_STARTUP and control.stage_since and now - control.stage_since >= STARTUP_FOR:
            control.stage = STAGE_RUNNING
            control.stage_since = now

        # Issue #200: the house battery ends its part of "Charge now".
        ended = battery_end(control, shared) if control.battery_way is not None else None
        if ended is not None:
            if control.battery_way == car_battery.WAY_MAX:
                set_battery(control, None)
                if charging and control.mode == MODE_MANUAL:
                    control.reason = REASON_MANUAL
                    control.last_adjust = None
                log(cid, f"goes on from the grid ({ended})")
            elif charging and control.mode == MODE_MANUAL:
                finish(cid, ended, charger)
                control.battery_note = ended
                continue
            else:
                clear_order(control, WHEN_NOW)
            control.battery_note = ended
        if (
            control.battery_way is not None
            and not shared.battery_splits_cars
            and other_cars_grid_w(cid, chargers, ctl) > 0
        ):
            control.battery_wait_until = now + BATTERY_WAIT_FOR
        if (
            charging
            and control.mode == MODE_MANUAL
            and control.battery_way == car_battery.WAY_ADAPT
            and battery_waits(control, now)
        ):
            control.offline_mode = MODE_MANUAL
            stop(cid, REASON_BATTERY_WAITS)
            continue

        if control.order_replaced:
            control.order_replaced = False
            mode = control.mode or control.fuse_paused_mode
            km, full = (
                (control.now_km, control.now_full)
                if mode == MODE_MANUAL
                else (control.tonight_km, control.tonight_full)
            )
            if mode in (MODE_MANUAL, MODE_TONIGHT) and (km is not None or full):
                control.target_km, control.target_full = order_target(charger, mode, km, full)
                log(cid, f"new order {mode} ({'full' if full else f'{km} km from now'})")

        if control.fuse_pause_since is not None:
            if _paused_order_reset(control):
                control.mode = control.fuse_paused_mode
                clear_fuse_pause(control)
                finish(cid, REASON_ORDER_RESET)
                continue
            if control.fuse_paused_mode in PLANNED_MODES and charger.night_hold:
                # Issue #198: its period ended meanwhile. The daily charge
                # needs nothing kept: its km are the daily limit's.
                control.plan_paused = True
                if control.fuse_paused_mode == MODE_TONIGHT:
                    control.offline_mode = MODE_TONIGHT
                clear_fuse_pause(control)
        if control.fuse_pause_since is not None:
            # An order placed meanwhile waits for the same room.
            order = wanted_order(charger, control, now)
            if order is not None and (
                control.fuse_paused_mode not in ORDER_MODES
                or (order[0] == MODE_MANUAL and control.fuse_paused_mode != MODE_MANUAL)
            ):
                control.fuse_paused_mode = order[0]
                control.target_km, control.target_full = order_target(charger, *order)
            if not fuse_room(charger, control, shared, combined_a, FUSE_FACTOR):
                control.fuse_room_since = None
            elif control.fuse_room_since is None:
                control.fuse_room_since = now
            if (
                control.fuse_room_since is None
                or now - control.fuse_room_since < FUSE_RESUME_AFTER
                or charger.state not in (*_IDLE_STATES, *_ACTIVE_STATES, STATE_NO_DEMAND)
            ):
                control.reason = REASON_FUSE_PAUSED
                continue
            mode = control.fuse_paused_mode
            clear_fuse_pause(control)
            if mode in ORDER_MODES:
                start_order(cid, charger, mode, None, control.target_full, resume=True)
                charging = True

        # Issue #194: a charge the user ordered -- no price, sun, buffer or
        # deferral; it stops when the km are reached or the car is full.
        if charging and control.mode in ORDER_MODES:
            if control.mode == MODE_MANUAL and not has_now_order(control):
                finish(cid, REASON_ORDER_RESET, charger)
                continue
            if control.mode == MODE_TONIGHT and not has_tonight_order(control):
                finish(cid, REASON_ORDER_RESET, charger)
                continue
            waking = control.mode in PLANNED_MODES and wake_car(cid, charger)
            if control.command != COMMAND_CHARGE:
                continue
            if control.mode in PLANNED_MODES and shared.charger_control and not waking:
                note_failure(charger, control, now)
            if charger.state == STATE_NO_DEMAND and not waking:
                finish(cid, REASON_CAR_FULL)
                continue
            if (
                control.target_km is not None
                and charger.km_charged is not None
                and charger.km_charged >= control.target_km
            ):
                finish(cid, REASON_KM_REACHED, charger)
                continue
            if control.mode in PLANNED_MODES and charger.night_hold:
                if control.mode == MODE_TONIGHT:
                    control.offline_mode = MODE_TONIGHT
                control.plan_paused = True
                clear_wake(control)
                # Not STAGE_IDLE: the charger still reads active for a moment.
                stop(cid, REASON_CHEAPER_LATER)
                continue
        wanted = wanted_order(charger, control, now)
        if wanted is not None and wanted[0] != control.mode:
            mode, km, full = wanted
            waking = mode in PLANNED_MODES and control.wake_off_until is not None
            if waking and now < control.wake_off_until:
                control.reason = REASON_WAKING
                continue
            if charger.state == STATE_NO_DEMAND and not waking:
                if mode == MODE_MANUAL:
                    clear_order(control, WHEN_NOW)
                    control.reason = REASON_CAR_FULL
                elif mode == MODE_DAILY:
                    control.daily_done_night = now.date()
                continue
            if charger.state in _IDLE_STATES or charger.state in _ACTIVE_STATES or waking:
                resume = control.offline_mode == mode and (control.target_full or control.target_km is not None)
                # A new order takes over whatever charges now; "Charge now"
                # also over tonight's and the daily charge.
                if not charging and not fuse_room(charger, control, shared, combined_a, FUSE_CUT_FACTOR):
                    # Issue #202: no room for even 6 A -- wait for it.
                    if not resume:
                        control.target_km, control.target_full = order_target(charger, mode, km, full)
                    control.mode = mode
                    pause(cid)
                    continue
                start_order(cid, charger, mode, km, full, resume)
                charging = True
        if charging and control.mode in ORDER_MODES:
            _check_phase_attempts(cid, charger, control, now, log)
            active.append(cid)
            continue

        # Issue #194: a charge started outside PwMngt without surplus is
        # only followed -- no stop, no logbook -- unless PwMngt steers the
        # chargers (#199).
        if charging and control.mode == MODE_EXTERNAL:
            if shared.charger_control:
                stop(cid, REASON_EXTERNAL_STOPPED)
                continue
            if charger.state in _ACTIVE_STATES:
                control.current_a = int(charger.current_a or control.current_a or MIN_CURRENT_A)
                control.phases = calc_phases(charger, control)
                control.reason = REASON_EXTERNAL
                control.paused_since = None
            elif charger.state == STATE_PAUSED and (
                control.paused_since is None or now - control.paused_since < EXTERNAL_PAUSE_GRACE
            ):
                control.paused_since = control.paused_since or now
            else:
                control.paused_since = None
                control.command = COMMAND_STOP
                control.mode = None
                control.current_a = 0
                control.stage = STAGE_IDLE
                control.stage_since = now
                control.reason = REASON_WAITING
            continue

        if charger.deferred_until is not None and now < charger.deferred_until:
            stop(cid, REASON_DEFERRED, STAGE_IDLE)
            continue

        if not charging and control.stage == STAGE_IDLE and charger.state in _ACTIVE_STATES:
            surplus = outside_charge_on_surplus(charger, control, shared)
            control.command = COMMAND_CHARGE
            control.current_a = int(charger.current_a or MIN_CURRENT_A)
            control.phases = calc_phases(charger, control)
            control.stage = STAGE_RUNNING
            control.stage_since = now
            if not surplus:
                # Issue #194: Node-RED's night or manual charge, or the
                # charger's own app -- stopped while PwMngt steers (#199).
                if shared.charger_control:
                    stop(cid, REASON_EXTERNAL_STOPPED)
                    continue
                control.mode = MODE_EXTERNAL
                control.reason = REASON_EXTERNAL
                continue
            # Issue #193: a charge PwMngt didn't start, with surplus, is
            # followed as a solar charge -- comparable with Node-RED.
            control.mode = MODE_PV
            control.reason = REASON_SURPLUS
            charging = True
        blocked = solar_blocked(charger, shared)
        if charging and blocked is not None:
            stop(cid, blocked)
            continue
        if charging:
            _check_phase_attempts(cid, charger, control, now, log)
            active.append(cid)
        elif has_now_order(control) and battery_waits(control, now):
            control.reason = REASON_BATTERY_WAITS
        elif charger.night_hold:
            control.reason = REASON_CHEAPER_LATER
        elif control.stage == STAGE_STOPPED:
            control.reason = REASON_STOP_HOLD
        elif has_tonight_order(control):
            control.reason = REASON_ORDERED_TONIGHT

    # Pass 2: adjust the running charges (at most every ADJUST_EVERY).
    adjustable = []
    for cid in active:
        charger, control = chargers[cid], ctl[cid]
        if control.phase_switch_until is not None and now < control.phase_switch_until:
            control.reason = REASON_PHASE_SWITCHING
            continue
        if charger.state not in _ACTIVE_STATES and charger.state not in _IDLE_STATES and charger.state != STATE_NO_DEMAND:
            # Offline ("Unknown"): hold, then stop.
            control.offline_runs += 1
            if control.offline_runs <= OFFLINE_HOLD_RUNS:
                control.reason = REASON_OFFLINE_HOLD
                continue
            control.offline_mode = control.mode if control.mode in (MODE_MANUAL, MODE_TONIGHT) else None
            stop(cid, REASON_OFFLINE)
            continue
        control.offline_runs = 0
        if control.last_adjust is not None and now - control.last_adjust < ADJUST_EVERY:
            continue
        adjustable.append(cid)

    requests: dict[str, tuple[int, bool]] = {}
    running = [cid for cid in active if ctl[cid].command == COMMAND_CHARGE]
    # Node-RED's 6 A start and its phase-up while charging on 1 phase come
    # first for an ordered charge too; the pair's split and the combined
    # maximum include it.
    if len(running) == 2 and len(adjustable) >= 1:
        prio_id = shared.priority if shared.priority in running else running[0]
        other_id = next(cid for cid in running if cid != prio_id)
        p_a, o_a, share = pair_currents(
            (chargers[prio_id], ctl[prio_id]), (chargers[other_id], ctl[other_id]), shared
        )
        requests[prio_id] = (p_a, share)
        requests[other_id] = (o_a, share)
    else:
        for cid in adjustable:
            if ctl[cid].mode in ORDER_MODES:
                requests[cid] = (order_request(chargers[cid], ctl[cid], shared), True)
            else:
                requests[cid] = single_current(chargers[cid], ctl[cid], shared)

    for cid in adjustable:
        control = ctl[cid]
        if control.battery_way != car_battery.WAY_ADAPT or not battery_feeds(control, now):
            continue
        # Issue #200: at most what the battery delivers.
        wanted_a, _ = requests.get(cid, (CHARGER_MAX_CURRENT_A, True))
        if wanted_a != CHARGER_MAX_CURRENT_A + 1:
            adapted_a = adapt_request(chargers[cid], control, shared, other_cars_grid_w(cid, chargers, ctl))
            requests[cid] = (min(wanted_a, adapted_a), True)

    evening_gives_way = _evening_gives_way(running, chargers, ctl, shared)
    for cid in adjustable:
        if cid not in requests:
            continue
        charger, control = chargers[cid], ctl[cid]
        request, share = requests[cid]
        if control.battery_one_phase and request == MIN_CURRENT_A - 1:
            control.last_adjust = now
            _order_phases(cid, control, 1, now, log, REASON_PHASE_DOWN)
            continue
        if control.mode in ORDER_MODES:
            # Never stopped or phased down for want of sun -- below 6 A
            # (the fuse) it stays at 6 A, like Node-RED's charger 2.
            if request == CHARGER_MAX_CURRENT_A + 1:
                decision, _ = after_request(request, charger, control, shared, share)
            else:
                decision = request
            if decision != CHARGER_MAX_CURRENT_A + 1:
                decision = max(MIN_CURRENT_A, min(decision, order_max_a(charger, control)))
            reason = order_reason(control, now)
        else:
            decision, reason = after_request(request, charger, control, shared, share)
            if evening_gives_way == cid and decision in (0, MIN_CURRENT_A):
                # Issue #197: 1 phase leaves the battery more; then stop.
                one_phase = can_switch_phases(charger) and (control.phases or calc_phases(charger, control)) != 1
                decision = MIN_CURRENT_A - 1 if one_phase else 0
                reason = REASON_BATTERY_FIRST
                control.evening_short_since = None
        control.last_adjust = now
        if decision == 0:
            stop(cid, reason)
            continue
        if decision == MIN_CURRENT_A - 1:
            if charger.charger_type != _EASEE:
                stop(cid, reason)
                continue
            _order_phases(cid, control, 1, now, log, REASON_PHASE_DOWN)
            continue
        if decision == CHARGER_MAX_CURRENT_A + 1:
            _order_phases(cid, control, 3, now, log, REASON_PHASE_UP)
            control.phase_attempts += 1
            control.phase_attempt_at = now
            continue
        control.current_a = int(min(decision, CHARGER_MAX_CURRENT_A))
        startup_hold = control.stage == STAGE_STARTUP and decision == MIN_CURRENT_A and control.mode == MODE_PV
        control.reason = REASON_STARTUP if startup_hold else reason
        if control.phases is None:
            control.phases = calc_phases(charger, control)

    running = [cid for cid in active if ctl[cid].command == COMMAND_CHARGE]
    if combined_a is not None:
        for cid in running:
            control = ctl[cid]
            if combined_a < MIN_CURRENT_A:
                pause(cid)
            elif control.current_a > combined_a:
                control.current_a = combined_a
                control.reason = REASON_COMBINED
        running = [cid for cid in running if ctl[cid].command == COMMAND_CHARGE]
    _cut_for_fuse(running, ctl, shared)
    overloaded = _fuse_pause_due(running, chargers, ctl, shared)
    if overloaded is not None:
        pause(overloaded)

    for cid in running:
        control = ctl[cid]
        if control.command == COMMAND_CHARGE and control.mode in PLANNED_MODES and control.wake_tries > WAKE_MAX:
            control.reason = REASON_NOT_STARTING

    # Pass 3: starts.
    for cid, charger in chargers.items():
        control = ctl[cid]
        if (
            not charger.installed
            or control.operator
            or control.command == COMMAND_CHARGE
            or charger.state not in _IDLE_STATES
            or (charger.deferred_until is not None and now < charger.deferred_until)
        ):
            if cid in installed and charger.state == STATE_NO_DEMAND and control.command != COMMAND_CHARGE:
                control.reason = REASON_NO_DEMAND
            continue
        if control.stage != STAGE_IDLE or control.fuse_pause_since is not None:
            continue
        if combined_a is not None and combined_a < MIN_CURRENT_A:
            control.reason = REASON_FUSE_PAUSED
            continue
        other_ids = [o for o in installed if o != cid]
        other = (chargers[other_ids[0]], ctl[other_ids[0]]) if other_ids else None
        reason = start_reason(charger, control, other, shared)
        if reason is None:
            if has_now_order(control) and battery_waits(control, now):
                control.reason = REASON_BATTERY_WAITS
            elif has_tonight_order(control) or charger.night_hold:
                if control.wake_off_until is None:
                    control.reason = _tonight_reason(charger)
            elif (blocked := solar_blocked(charger, shared)) is not None:
                control.reason = blocked
            elif control.priority_repeats:
                control.reason = REASON_WAITING_PRIORITY
            elif (shared.balance_15_min or 0) >= start_threshold_w(charger, control):
                # Issue #197: enough for the car, but not for both.
                control.reason = REASON_BATTERY_FIRST
            else:
                control.reason = REASON_WAITING
            continue
        control.priority_repeats = 0
        control.command = COMMAND_CHARGE
        control.mode = MODE_PV
        control.current_a = MIN_CURRENT_A
        control.phases = 1 if can_switch_phases(charger) else calc_phases(charger, control)
        control.stage = STAGE_STARTUP
        control.stage_since = now
        control.reason = reason
        control.last_adjust = now
        log(cid, f"start pv ({reason}), {control.phases} phase(s)")
    return result


def _tonight_reason(charger: ChargerInputs) -> str:
    return REASON_CHEAPER_LATER if charger.night_hold else REASON_ORDERED_TONIGHT


def _watch_operator(charger: ChargerInputs, control: ChargerControl, now: datetime) -> None:
    """Issue #202: the operator runs this charger. The command only tells
    what the charger does, and nothing ordered is left to start when the
    charger comes back to PwMngt."""
    clear_order(control, WHEN_NOW)
    clear_order(control, WHEN_TONIGHT)
    charging = charger.state in _ACTIVE_STATES
    control.command = COMMAND_CHARGE if charging else COMMAND_STOP
    control.mode = MODE_EXTERNAL if charging else None
    control.current_a = int(charger.current_a or 0) if charging else 0
    control.phases = charger.measured_phases if charging else None
    control.reason = REASON_OPERATOR
    stage = STAGE_RUNNING if charging else STAGE_IDLE
    if control.stage != stage:
        control.stage = stage
        control.stage_since = now
    control.car_connected = charger.state not in (None, STATE_NO_CAR)
    if not control.car_connected:
        control.car_phases = None
    clear_fuse_pause(control)
    control.target_km = None
    control.target_full = False
    control.phase_attempts = 0
    control.phase_attempt_at = None
    control.phase_switch_until = None
    control.priority_repeats = 0
    control.offline_runs = 0
    control.wait_since = None
    control.paused_since = None


def fuse_excess_a(shared: SharedInputs) -> float:
    """Issue #199: how far (A) the most loaded phase is above fuse x
    FUSE_CUT_FACTOR -- 0 when it isn't, or the fuse isn't known."""
    if not shared.fuse_a:
        return 0.0
    return max(max(shared.fuse_loads_a) - shared.fuse_a * FUSE_CUT_FACTOR, 0.0)


def _cut_for_fuse(running: list[str], ctl: dict[str, ChargerControl], shared: SharedInputs) -> None:
    """Issue #199: the fast fuse cut -- see the module docstring. The
    charger that isn't prioritized goes down first."""
    excess = math.ceil(fuse_excess_a(shared))
    if excess <= 0:
        return
    now = shared.now
    for cid in sorted(running, key=lambda cid: cid == shared.priority):
        control = ctl[cid]
        if control.last_adjust is not None and now - control.last_adjust < FUSE_CUT_HOLD:
            continue
        cut = min(excess, control.current_a - MIN_CURRENT_A)
        if cut <= 0:
            continue
        control.current_a -= cut
        control.reason = REASON_FUSE
        control.last_adjust = now
        excess -= cut
        if excess <= 0:
            return


def _fuse_phases(charger: ChargerInputs, control: ChargerControl) -> tuple[int, ...]:
    """The house phases a charge loads -- all it may be on, when a 1-phase
    charge's phase isn't learned yet."""
    if calc_phases(charger, control) == 1 and charger.house_phase is not None:
        return (charger.house_phase,)
    return (0, 1, 2)


def _fuse_pause_due(
    running: list[str],
    chargers: dict[str, ChargerInputs],
    ctl: dict[str, ChargerControl],
    shared: SharedInputs,
) -> str | None:
    """Issue #202: the charge to pause now, see the module docstring --
    one at a time, so its effect shows before the next."""
    limit = shared.fuse_a * FUSE_CUT_FACTOR if shared.fuse_a else None
    due = None
    waiting = False
    for cid in sorted(running, key=lambda cid: cid == shared.priority):
        control = ctl[cid]
        over = limit is not None and any(
            shared.fuse_loads_a[i] > limit for i in _fuse_phases(chargers[cid], control)
        )
        # A charge before it in line still has current to give.
        if not over or waiting or due is not None or control.current_a > MIN_CURRENT_A:
            waiting = waiting or over
            control.fuse_over_since = None
            continue
        waiting = True
        if control.fuse_over_since is None:
            control.fuse_over_since = shared.now
        elif shared.now - control.fuse_over_since >= FUSE_PAUSE_AFTER:
            due = cid
    return due


def _evening_gives_way(
    running: list[str],
    chargers: dict[str, ChargerInputs],
    ctl: dict[str, ChargerControl],
    shared: SharedInputs,
) -> str | None:
    """Issue #197: the solar charge that gives way to the battery's evening --
    it has been at 6 A for EVENING_SHORT_FOR while the battery got too little;
    the charger without priority first. A charge starting up is let be."""
    solar = [cid for cid in running if ctl[cid].mode == MODE_PV]
    short = evening_short(shared)
    due = []
    for cid, control in ctl.items():
        switching = control.phase_switch_until is not None and shared.now < control.phase_switch_until
        if (
            cid not in solar
            or not short
            or switching
            or control.stage == STAGE_STARTUP
            or control.current_a > MIN_CURRENT_A
        ):
            control.evening_short_since = None
        elif control.evening_short_since is None:
            control.evening_short_since = shared.now
        elif shared.now - control.evening_short_since >= EVENING_SHORT_FOR:
            due.append(cid)
    if not due:
        return None
    first = next((cid for cid in due if cid != shared.priority), due[0])
    for cid in due:
        if cid != first:
            # The other one's charge ends now -- look again after that.
            ctl[cid].evening_short_since = shared.now
    return first


def _order_phases(
    cid: str,
    control: ChargerControl,
    phases: int,
    now: datetime,
    log: Callable[[str, str], None],
    reason: str,
) -> None:
    """Node-RED's "Faseskift": 6 A on the new phases, a pause while the
    charger switches, and no new phase-up for PHASE_SWITCH_LOCK."""
    control.phases = phases
    control.current_a = MIN_CURRENT_A
    control.reason = reason
    control.phase_switch_until = now + PHASE_SWITCH_PAUSE
    control.phase_lock_until = now + PHASE_SWITCH_LOCK
    log(cid, f"phase switch to {phases} phase(s)")


def _check_phase_attempts(
    cid: str,
    charger: ChargerInputs,
    control: ChargerControl,
    now: datetime,
    log: Callable[[str, str], None],
) -> None:
    """Issue #193: 3 phases ordered, but the car draws fewer after
    PHASE_RETRY_AFTER: a car that drew more earlier this session failed
    to switch -- try again; else up to PHASE_MAX_ATTEMPTS tries, then the
    measured phases are the car's ceiling for the session -- at once when
    that is what the car is remembered to use."""
    if (
        control.phases != 3
        or control.phase_attempt_at is None
        or charger.measured_phases is None
        or charger.measured_phases >= 3
        or now - control.phase_attempt_at < PHASE_RETRY_AFTER
    ):
        return
    measured = charger.measured_phases
    as_remembered = measured == charger.car_phases_known
    if (charger.session_phases or 0) > measured or (
        control.phase_attempts < PHASE_MAX_ATTEMPTS and not as_remembered
    ):
        log(cid, f"phase switch to 3 failed ({measured} phase(s)), trying again")
        _order_phases(cid, control, 3, now, log, REASON_PHASE_RETRY)
        if (charger.session_phases or 0) <= measured:
            control.phase_attempts += 1
        control.phase_attempt_at = now
        return
    control.car_phases = measured
    control.phases = measured
    control.phase_attempt_at = None
    log(cid, f"car charges on {measured} phase(s) only")


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


RunListener = Callable[[], None]


class ChargerCommandController:
    """Reads the chargers and the shared inputs every CHECK_INTERVAL, runs
    the decision and tells the command sensors."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, trackers: dict[str, ChargerTracker]
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.trackers = trackers
        # Issue #203: only the chargers set up in the wizard.
        self._chargers = installed_chargers(entry)
        self.controls: dict[str, ChargerControl] = {c["id"]: ChargerControl() for c in self._chargers}
        self.deferred_until: dict[str, datetime | None] = {c["id"]: None for c in self._chargers}
        # The defer select's option at the previous run -- a change starts
        # or ends a deferral. Read each run rather than subscribed: the
        # select platform is set up after the sensors.
        self._defer_options: dict[str, str | None] = {}
        self._listeners: dict[str, Callable[[], None]] = {}
        # Issue #198: when tonight's orders charge. Imported here, as the
        # plan builds on this module.
        from .car_night_plan import NightPlanner

        self.planner = NightPlanner(hass, entry)
        # Issue #229: tells the user when a car doesn't charge as planned.
        from .car_charge_alert import CarChargeAlerts

        self._alerts = CarChargeAlerts(hass, entry)
        self._alerts_failed = False
        # Issue #217: the chargers with no car, where an order waited at the
        # previous run.
        self._waiting: set[str] = set()
        self._run_listeners: list[RunListener] = []
        self._names: dict[str, str] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        # Issue #196: which house phase each charger is on, and the shared
        # power budget with the battery.
        self.learners: dict[str, HousePhaseLearner] = {c["id"]: HousePhaseLearner() for c in self._chargers}
        self._budget = get_budget(entry.entry_id)
        self._battery_pct_told: object = None
        # Issue #198: the hours last told to the battery's plan.
        self._night_hours_told: dict[str, dict[int, float]] = {}
        self._night_hours_failed = False
        # Issue #206: the car at each charger.
        self.cars: CarSessions = get_car_sessions(entry.entry_id)
        self._cars_told: object = None
        # The car and its remembered phases at the previous run.
        self._known_phases: dict[str, list] = {}
        # Issue #200: the grid's latest readings (W, + = import).
        self._grid_samples: deque[float] = deque(maxlen=_GRID_SAMPLES)
        # Issue #197, shown on the sensor: the sun kept for the battery (W)
        # and whether the battery's plan sells the sun this hour.
        self.battery_reserve = 0
        self.sun_sold = False

    @callback
    def async_register(self, charger_id: str, name: str, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners[charger_id] = listener
        self._names[charger_id] = name
        if not self._unsubs:
            self._unsubs.append(async_track_time_interval(self.hass, self._async_run, CHECK_INTERVAL))
            self._unsubs.append(
                async_dispatcher_connect(self.hass, signal_car_charge(self.entry.entry_id), self._async_order)
            )
            self._unsubs.append(
                async_dispatcher_connect(
                    self.hass, signal_charger_setting(self.entry.entry_id), self._async_setting_changed
                )
            )
            self._unsubs.append(
                async_dispatcher_connect(
                    self.hass, signal_change_car_battery(self.entry.entry_id), self._async_change_battery
                )
            )

        @callback
        def _remove() -> None:
            self._listeners.pop(charger_id, None)
            if not self._listeners:
                for unsub in self._unsubs:
                    unsub()
                self._unsubs.clear()
                car_battery.async_grant(self.hass, self.entry.entry_id, None)

        return _remove

    @callback
    def async_add_run_listener(self, listener: RunListener) -> CALLBACK_TYPE:
        """Called after each run, once the command sensors are told."""
        self._run_listeners.append(listener)
        return lambda: self._run_listeners.remove(listener)

    @callback
    def restore(self, charger_id: str, data: dict) -> None:
        """Everything decided before a restart -- the command, the stage
        and its start time (a startup still ends 10 min after it began),
        the phase attempts and the deferral."""
        control = data.get("control")
        if isinstance(control, dict):
            self.controls[charger_id] = control_from_dict(control)
            # At once, so the battery isn't locked for the car (#33) until
            # the first run.
            if battery_feeds(self.controls[charger_id], dt_util.now()):
                self._grant_battery(dt_util.now())
        until = data.get("deferred_until")
        self.deferred_until[charger_id] = dt_util.parse_datetime(until) if until else None
        if charger_id in self.learners:
            self.learners[charger_id].restore(data.get("house_phase_learning"))
        self.cars.sessions[charger_id] = session_from_dict(data.get("car_session"))
        if isinstance(data.get("known_phases"), list):
            self._known_phases[charger_id] = data["known_phases"]
        self.planner.restore(charger_id, data.get("night_plan"))

    def stored_data(self, charger_id: str) -> dict:
        until = self.deferred_until.get(charger_id)
        return {
            "control": control_to_dict(self.controls[charger_id]),
            "deferred_until": until.isoformat() if until else None,
            "house_phase_learning": self.learners[charger_id].as_dict() if charger_id in self.learners else None,
            "car_session": session_to_dict(self.cars.session(charger_id)),
            "known_phases": self._known_phases.get(charger_id),
            "night_plan": self.planner.stored(charger_id),
        }

    async def _async_setting_changed(self) -> None:
        await self._async_run()

    async def _async_order(
        self,
        charger_id: str,
        when: str,
        km: int | None,
        full: bool,
        reset: bool,
        way: str = WAY_MIDNIGHT,
        end_hour: int = NIGHT_END_HOUR,
        battery_way: str | None = None,
        battery_stop_soc: float | None = None,
    ) -> None:
        """Issue #194: pwmngt.charge_car / pwmngt.reset_car_charge."""
        control = self.controls.get(charger_id)
        if control is None:
            return
        if reset:
            clear_order(control, when)
        else:
            place_order(control, when, km, full, dt_util.now(), way, end_hour, battery_way, battery_stop_soc)
            if battery_way is not None:
                self._take_battery(charger_id)
        await self._async_run()

    async def _async_change_battery(self, charger_id: str, way: str | None, stop_soc: float | None) -> None:
        """Issue #200: pwmngt.set_car_battery."""
        control = self.controls.get(charger_id)
        if control is None or not has_now_order(control):
            return
        change_battery(control, way, stop_soc)
        if way is not None:
            self._take_battery(charger_id)
        await self._async_run()

    def _take_battery(self, charger_id: str) -> None:
        """Issue #200: one car at a time -- the newest choice wins."""
        for other, control in self.controls.items():
            if other != charger_id and control.battery_way is not None:
                control.battery_taken = True

    def _grant_battery(self, now: datetime) -> None:
        """Issue #200: tell the battery which car it may charge now."""
        grant = next(
            (
                car_battery.CarBattery(charger_id, control.battery_stop_soc or 0.0)
                for charger_id, control in self.controls.items()
                if battery_feeds(control, now)
            ),
            None,
        )
        car_battery.async_grant(self.hass, self.entry.entry_id, grant)

    def _update_deferrals(self, now: datetime) -> None:
        """A changed "Defer surplus charging" option starts or ends a
        deferral: "4 hours" from now, "Until tomorrow" until midnight."""
        for charger in self._chargers:
            charger_id = charger["id"]
            option = self._state(self._charger_entity_id("select", charger_id, "defer_surplus_charging"))
            previous = self._defer_options.get(charger_id, option)
            self._defer_options[charger_id] = option
            if option == previous:
                continue
            if option == _DEFER_4_HOURS:
                self.deferred_until[charger_id] = now + timedelta(hours=_DEFER_HOURS)
            elif option == _DEFER_TOMORROW:
                self.deferred_until[charger_id] = dt_util.start_of_local_day(now + timedelta(days=1))
            else:
                self.deferred_until[charger_id] = None

    async def _async_run(self, _now: datetime | None = None) -> None:
        # Imported here, as it builds on this module (like NightPlanner).
        from .car_orders import follow_cars, needs_stated, remember_daily_done

        shared = self._shared_inputs()
        self.battery_reserve = round(battery_reserve_w(shared))
        self.sun_sold = shared.sun_sold
        self._update_deferrals(shared.now)
        await self._async_update_cars(shared.now)
        chargers = {c["id"]: self._charger_inputs(c["id"]) for c in self._chargers}
        self._take_changed_phases()
        max_loads = follow_cars(self.hass, self.entry, self.cars, chargers, self.controls, shared.now)
        if any(needs_stated(self.entry, self.cars, cid, control) for cid, control in self.controls.items()):
            # An order that just moved here brings what is on its car.
            await self._async_update_cars(shared.now)
        await self._async_set_max_loads(chargers, max_loads)
        await self._async_end_deferrals(shared.now)
        loads = self._raw_fuse_loads()
        self._learn_house_phases(shared.now, loads)
        for charger_id, charger in chargers.items():
            self.planner.update(
                charger_id, charger, self.controls[charger_id], self.cars, shared.fuse_a, shared.now
            )
        self._share_night_hours(chargers, shared)
        shared.fuse_readable = all(load is not None for load in loads)
        if self._budget.battery(dt_util.utcnow()) is not None:
            shared.battery_grid_w = max(-(shared.battery_power_w or 0.0), 0.0)
            self._refresh_budget_battery(shared)
        shared.budget = self._allocate_budget(chargers, shared, loads)
        missing = self._missing_kwh(chargers)
        done_before = {charger_id: control.daily_done_night for charger_id, control in self.controls.items()}
        result = run(chargers, self.controls, shared)
        was_full = {charger_id: control.car_full for charger_id, control in self.controls.items()}
        self.controls = result.controls
        # Before the chargers' State below, which locks the battery (#33).
        self._grant_battery(shared.now)
        self._remember_phases(chargers)
        self._remember_night_charge(was_full)
        remember_daily_done(self.hass, self.entry, self.cars, self.controls, done_before)
        for event in result.events:
            self._log(event)
        self._check_alerts(chargers, missing, shared.now)
        await self._async_ask_stopped_cars(shared.now)
        for charger_id, control in self.controls.items():
            # Issue #194: the charger's State reads "Active - manual" while
            # an ordered or outside charge runs.
            self.trackers[charger_id].set_manual(
                control.command == COMMAND_CHARGE and control.mode in MANUAL_STATE_MODES
            )
        for listener in list(self._listeners.values()):
            listener()
        for run_listener in list(self._run_listeners):
            run_listener()

    def _missing_kwh(self, chargers: dict[str, ChargerInputs]) -> dict[str, float | None]:
        """Issue #229: what each night's charge misses, before the run. An
        error in the alerts must never stop the chargers; logged once."""
        from .car_charge_alert import missing_kwh

        try:
            return {
                charger_id: missing_kwh(
                    self.planner.plans.get(charger_id),
                    charger,
                    self.controls[charger_id],
                    self.cars.current_car(self.entry, charger_id),
                    self.cars.states.get(charger_id) or CarState(),
                )
                for charger_id, charger in chargers.items()
            }
        except Exception:  # noqa: BLE001
            self._alert_error()
            return {}

    def _check_alerts(
        self, chargers: dict[str, ChargerInputs], missing: dict[str, float | None], now: datetime
    ) -> None:
        try:
            for charger_id, charger in chargers.items():
                told = self._alerts.check(
                    charger_id,
                    self._names.get(charger_id, charger_id),
                    charger,
                    self.controls,
                    self.cars.current_car(self.entry, charger_id),
                    self.planner.plans.get(charger_id),
                    missing.get(charger_id),
                    self.cars.states.get(charger_id) or CarState(),
                    now,
                )
                if told:
                    self._log(Event_(charger_id, told))
        except Exception:  # noqa: BLE001
            self._alert_error()

    async def _async_ask_stopped_cars(self, now: datetime) -> None:
        """Ask a car that stopped early for its own figure, once, before the
        user is told."""
        for charger_id, control in self.controls.items():
            wait = control.alert_wait
            car = self.cars.current_car(self.entry, charger_id)
            session = self.cars.session(charger_id)
            if not wait or wait["asked"] or car is None or not may_request(car, session, now):
                continue
            if await async_request_data(self.hass, car, session, now):
                wait["asked"] = True
                self._log(Event_(charger_id, f"{car.name} stopped early: asked it for new data"))

    def _alert_error(self) -> None:
        if not self._alerts_failed:
            LOGGER.exception("Checking whether the cars charge as planned failed")
            self._alerts_failed = True

    def _share_night_hours(self, chargers: dict[str, ChargerInputs], shared: SharedInputs) -> None:
        """Issue #198: tell the battery's plan which night hours the cars
        take a part of. An error here must never stop the chargers: without
        it the battery plans as if there were no cars."""
        # Imported here, as it builds on this module (like NightPlanner).
        from .car_night_plan import battery_shares

        try:
            shares = battery_shares(
                self.hass, self.entry, self.planner.plans, chargers, self.cars, self._house_phase, shared
            )
            self._night_hours_failed = False
        except Exception:  # noqa: BLE001
            shares = {}
            if not self._night_hours_failed:
                LOGGER.exception("The cars' night hours for the battery plan failed")
                self._night_hours_failed = True
        self._budget.set_car_shares(shares)
        told = self._night_hours_told
        if any(shares_differ(shares.get(night, {}), told.get(night, {})) for night in {*shares, *told}):
            self._night_hours_told = shares
            async_dispatcher_send(self.hass, signal_car_hours(self.entry.entry_id))

    def _house_phase(self, charger_id: str) -> int | None:
        return self.learners[charger_id].for_charge(self.trackers[charger_id].data.phase_currents)

    async def _async_set_max_loads(self, chargers: dict[str, ChargerInputs], max_loads: dict[str, int]) -> None:
        """"Charger max load" is for the car plugged in: unplugging sets it
        back to 16 A (Claus 2026-12-21) -- once no order waits there for the
        car. max_loads: where an order moved with its car (#217)."""
        for charger_id, charger in chargers.items():
            control = self.controls[charger_id]
            no_car = charger.state == STATE_NO_CAR
            waiting = no_car and has_tonight_order(control)
            left_empty = no_car and not waiting and (control.car_connected or charger_id in self._waiting)
            if waiting:
                self._waiting.add(charger_id)
            else:
                self._waiting.discard(charger_id)
            amps = max_loads.get(charger_id, CHARGER_MAX_CURRENT_A if left_empty else None)
            if amps is None:
                continue
            charger.manual_max_a = amps
            entity_id = self._charger_entity_id("select", charger_id, "charger_max_load")
            if entity_id and self._state(entity_id) not in (None, str(amps)):
                await self.hass.services.async_call(
                    "select", "select_option", {"entity_id": entity_id, "option": str(amps)}
                )

    async def _async_end_deferrals(self, now: datetime) -> None:
        """"4 hours" and "Until tomorrow" go back to "Inactive" when the
        time is up (Node-RED's "Udskydning af PV")."""
        for charger_id, until in list(self.deferred_until.items()):
            if until is None or now < until:
                continue
            self.deferred_until[charger_id] = None
            entity_id = self._charger_entity_id("select", charger_id, "defer_surplus_charging")
            if entity_id:
                await self.hass.services.async_call(
                    "select", "select_option", {"entity_id": entity_id, "option": _DEFER_INACTIVE}
                )

    async def _async_update_cars(self, now: datetime) -> None:
        """Issue #206: the car at each charger -- unplugging goes back to
        the standard car, and a car with old data is asked for new."""
        from .car_orders import carry_stated, keep_stated

        for charger in self._chargers:
            charger_id = charger["id"]
            data = self.trackers[charger_id].data
            connected = None if data.state in (None, CHARGER_STATE_UNKNOWN) else data.state != STATE_NO_CAR
            charging = data.state in _ACTIVE_STATES
            control = self.controls[charger_id]
            if connected:
                carry_stated(self.entry, self.cars, charger_id, control, now)
            ask = self.cars.update(self.hass, self.entry, charger_id, connected, data.session_kwh, now, charging)
            if connected:
                keep_stated(self.entry, self.cars, charger_id, control)
            if ask is None or control.operator:
                continue
            session = self.cars.session(charger_id)
            if await async_request_data(self.hass, ask, session, now):
                self._log(Event_(charger_id, f"asked {ask.name} for new data ({session.requests})"))
        # A car is at one charger at a time (Claus 2026-12-20).
        for charger_id, car in self.cars.resolve_shared_cars(self.entry):
            self._log(Event_(charger_id, f"car changed to {car.name if car else 'guest'}: the car is at the other charger"))
        told = {
            charger_id: (self.cars.current_car(self.entry, charger_id), state)
            for charger_id, state in self.cars.states.items()
        }
        # "Skip daily charge tonight" is off again from 06 (#217).
        told["night"] = night_of(now)
        if told != self._cars_told:
            self._cars_told = told
            async_dispatcher_send(self.hass, signal_cars(self.entry.entry_id))

    def _take_changed_phases(self) -> None:
        """The car's phases were changed in its dialog: what was found this
        session no longer counts, or it would be written right back."""
        for charger_id, control in self.controls.items():
            car = self.cars.current_car(self.entry, charger_id)
            known = [car.car_id, car.phases] if car else None
            before = self._known_phases.get(charger_id)
            if known and before and before[0] == known[0] and before != known:
                control.car_phases = None
                control.phase_attempts = 0
            if known:
                self._known_phases[charger_id] = known
            else:
                self._known_phases.pop(charger_id, None)

    def _remember_phases(self, chargers: dict[str, ChargerInputs]) -> None:
        """Issue #206: the car's phases, kept on the car."""
        for charger_id, charger in chargers.items():
            car = self.cars.current_car(self.entry, charger_id)
            phases = phases_to_remember(charger, self.controls[charger_id])
            if car is not None and phases is not None and phases != car.phases:
                async_update_car(self.hass, self.entry, car.car_id, {CAR_PHASES: phases})
                self._known_phases[charger_id] = [car.car_id, phases]

    def _remember_night_charge(self, was_full: dict[str, bool]) -> None:
        """Issue #198: what a charge has shown about the car -- that it needs
        one period, and what its displayed km are worth when it is full."""
        for charger_id, control in self.controls.items():
            car = self.cars.current_car(self.entry, charger_id)
            updates: dict = {}
            if control.needs_one_period:
                control.needs_one_period = False
                if car is not None and not car.one_period:
                    updates[CAR_ONE_PERIOD] = True
                    self._log(Event_(charger_id, f"{car.name} didn't start after a pause: one period from now on"))
            if car is not None and control.car_full and not was_full.get(charger_id):
                learned = learned_range_km_per_kwh(
                    car, self.cars.session(charger_id), self.trackers[charger_id].data.session_kwh
                )
                if learned is not None:
                    updates[CAR_RANGE_KM_PER_KWH] = learned
            if updates:
                async_update_car(self.hass, self.entry, car.car_id, updates)

    def _learn_house_phases(self, now: datetime, loads: tuple[float | None, float | None, float | None]) -> None:
        """Issue #196: one sample per charger for learning its house phase."""
        for charger_id, learner in self.learners.items():
            message = learner.add(now, self.trackers[charger_id].data.phase_currents, loads)
            if message:
                LOGGER.info("PwMngt %s: %s", charger_id, message)
                self._log(Event_(charger_id, message))

    def _refresh_budget_battery(self, shared: SharedInputs) -> None:
        """Issue #220: the battery's running level and what it draws now."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self.entry)
        command = self.hass.states.get(entity_id) if entity_id else None
        now = dt_util.utcnow()
        self._budget.refresh_battery(
            shared.battery_grid_w,
            charge_level_pct(command.state) if command is not None else 0,
            command is not None
            and shared.battery_power_w is not None
            and now - command.last_changed >= CHARGE_SETTLE,
            now,
        )

    def _allocate_budget(
        self,
        chargers: dict[str, ChargerInputs],
        shared: SharedInputs,
        loads: tuple[float | None, float | None, float | None],
    ) -> dict[str, tuple[int, tuple[int, ...] | None]] | None:
        """Issue #196: the ordered charges' share of the power budget, with
        what the battery last wanted. The battery is told to check again
        when its own share changes."""
        budget = self._budget
        budget.active = shared.charger_control
        cars: list[CarWish] = []
        combined_a = combined_room_a(chargers, self.controls, shared)
        for cid in sorted(chargers, key=lambda cid: cid != shared.priority):
            charger, control = chargers[cid], self.controls[cid]
            running = control.command == COMMAND_CHARGE and control.mode in ORDER_MODES
            wanted = (
                charger.installed
                and not control.operator
                and charger.operator_controlled is not True
                and charger.state in (*_IDLE_STATES, *_ACTIVE_STATES)
                and (
                    wanted_order(charger, control, shared.now) is not None
                    # Issue #202: paused for the fuse -- the battery gives way.
                    or control.fuse_paused_mode in ORDER_MODES
                )
            )
            if not (running or wanted):
                continue
            if combined_a is not None and combined_a < MIN_CURRENT_A:
                # Issue #202: no room next to the operator's charge.
                continue
            phases = calc_phases(charger, control)
            data = self.trackers[cid].data
            house_phase = self.learners[cid].for_charge(data.phase_currents) if phases == 1 else None
            drawing = charger.state in _ACTIVE_STATES and (charger.power_w or 0) > 0
            current_a = (charger.power_w or 0) / (VOLTAGE * phases) if drawing else 0.0
            draw_share = car_draw_share(current_a, charger.current_a, data.power_at, data.current_at)
            if (
                running
                and charger.charger_type == _WALLBOX
                and charger.current_a
                and all(load is not None for load in loads)
                and report_is_stale(data.power_at, data.current_at)
            ):
                # Issue #212: else the car's own current counts as the
                # house's, and its charge goes up and down at every check.
                current_a = estimated_draw_a(
                    charger.current_a, loads, shared.battery_grid_w, phases, house_phase
                )
            max_a = order_max_a(charger, control)
            cars.append(
                CarWish(
                    charger_id=cid,
                    want_a=max_a if combined_a is None else min(max_a, combined_a),
                    current_a=current_a,
                    phases=phases,
                    house_phase=house_phase,
                    draw_share=draw_share,
                )
            )
        budget.cars = cars
        allocation = budget.allocate(shared.fuse_a, loads, shared.now)
        if allocation is None:
            return None
        told = allocation.battery_pct if allocation.battery_wanted else None
        if allocation.battery_wanted and told != self._battery_pct_told:
            async_dispatcher_send(self.hass, signal_power_budget(self.entry.entry_id))
        self._battery_pct_told = told
        return {
            cid: (amps, allocation.car_phases.get(cid))
            for cid, amps in allocation.cars_a.items()
        }

    def _raw_fuse_loads(self) -> tuple[float | None, float | None, float | None]:
        """The main fuse's phase loads -- 0 for a phase not picked in the
        wizard, None for a picked one that can't be read."""
        entity_map = self.entry.options.get(CONF_ENTITY_MAP, {})
        loads = []
        for key in (ENTITY_KEY_MAIN_FUSE_LOAD_L1, ENTITY_KEY_MAIN_FUSE_LOAD_L2, ENTITY_KEY_MAIN_FUSE_LOAD_L3):
            entity_id = entity_map.get(key)
            loads.append(_float(self._state(entity_id)) if entity_id else 0.0)
        return tuple(loads)

    def _log(self, event: Event_) -> None:
        name = self._names.get(event.charger_id, event.charger_id)
        entity_id = self._own_entity_id(event.charger_id)
        async_log_entry(self.hass, name, event.message, domain=DOMAIN, entity_id=entity_id)

    # -- reading -----------------------------------------------------------

    def _charger_inputs(self, charger_id: str) -> ChargerInputs:
        data = self.trackers[charger_id].data
        charger_type = self._option("select", f"{charger_id}_type")
        installed = charger_type not in (None, CHARGER_TYPE_NOT_INSTALLED, STATE_UNKNOWN, STATE_UNAVAILABLE)
        price = self._option("select", f"{charger_id}_pv_max_price")
        # None: a guest car -- no daily charge.
        car: Car | None = self.cars.current_car(self.entry, charger_id)
        session = data.phase_session
        draw_a = None
        if data.power_w and not report_is_stale(data.power_at, data.current_at):
            draw_a = data.power_w / (VOLTAGE * (session.phases or session.car_phases or 3))
        return ChargerInputs(
            charger_id=charger_id,
            installed=installed,
            charger_type=charger_type,
            state=data.state,
            power_w=data.power_w,
            current_a=data.current_a,
            measured_phases=session.phases,
            session_phases=session.car_phases,
            km_remaining=data.remaining,
            km_charged=data.km,
            manual_max_a=int(_float(self._option("select", f"{charger_id}_charger_max_load")) or CHARGER_MAX_CURRENT_A),
            daily_km=_daily_km(car.daily_limit) if car else None,
            daily_full=car is not None and car.daily_limit == CAR_DAILY_FULL,
            every_day=car is not None and car.charge_period == CAR_PERIOD_EVERY_DAY,
            car_phases_known=car.phases if car else None,
            skip_tonight=car is not None and car.skip_night == night_of(dt_util.now()).isoformat(),
            pv_max_price=None if price in (None, _CHARGE_ALWAYS) else _float(price),
            deferred_until=self.deferred_until.get(charger_id),
            operator_controlled=charger_properties.operator_controlled(self.hass, self.entry, charger_id),
            house_phase=self.learners[charger_id].for_charge(data.phase_currents),
            draw_a=draw_a,
        )

    def _shared_inputs(self) -> SharedInputs:
        # Imported here: battery_hold builds on the battery modules.
        from .battery_hold import battery_hold_supported

        hass, entry = self.hass, self.entry
        balance = self._balance_attributes()
        # Issue #197: the main meter's balance is unknown (None), not the
        # grid's, while that meter can't be read -- no solar charge starts.
        tenants_first = pv_properties.tenants_first(hass, entry)
        meter = MAIN_METER_PREFIX if tenants_first else ""
        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        fuse = _float(self._state(hub_properties.tariff_fuse_size_entity_id(hass, entry)))
        inverter_kw = _float(self._state(pv_properties.inverter_max_ac_kw_entity_id(hass, entry)))
        grid = self._map_power(ENTITY_KEY_GRID_POWER)
        bought = self._map_power(ENTITY_KEY_MAIN_METER_POWER) if tenants_first else grid
        if grid is None:
            self._grid_samples.clear()
        else:
            self._grid_samples.append(grid)
        priority = self._option("select", "charger_priority") or "Charger1"
        now = dt_util.now()
        return SharedInputs(
            now=now,
            balance_30_sec=_float(balance.get(f"{meter}balance_30_sec")),
            balance_15_min=_float(balance.get(f"{meter}balance_15_min_corrected")),
            balance_15_min_with_chargers=_float(balance.get(f"{meter}balance_15_min_corrected_with_chargers")),
            battery_soc=_float(self._state(pv_properties.battery_soc_entity_id(hass, entry))),
            battery_power_w=self._map_power(ENTITY_KEY_BATTERY_POWER),
            balance_5_min=_float(balance.get(f"{meter}balance_5_min")),
            grid_import_w=max(bought or 0.0, 0.0),
            battery_min_soc=_float(self._state(pv_properties.battery_data_entity_id(hass, entry))) or 0.0,
            pv_big_shifts=_float(self._state(pv_properties.pv_big_shifts_entity_id(hass, entry))) or 0.0,
            inverter_max_w=inverter_kw * 1000 if inverter_kw is not None else None,
            pv_direct_w=_float(self._state(entity_map.get(ENTITY_KEY_PV_DIRECT_CONSUMPTION))) or 0.0,
            sale_price=hub_properties.sale_price_now(hass, now)[0],
            fuse_limit_a=fuse * FUSE_FACTOR if fuse is not None else None,
            fuse_a=fuse,
            charger_control=charger_properties.charger_control_on(hass, entry),
            fuse_loads_a=tuple(
                _float(self._state(entity_map.get(key))) or 0.0
                for key in (ENTITY_KEY_MAIN_FUSE_LOAD_L1, ENTITY_KEY_MAIN_FUSE_LOAD_L2, ENTITY_KEY_MAIN_FUSE_LOAD_L3)
            ),
            start_soc=_buffer(self._option("select", "buffer_maximum_soc")),
            continue_soc=_buffer(self._option("select", "buffer_minimum_soc")),
            min_pv_share=_float(self._option("select", "minimum_solar_power_to_charge")) or 90.0,
            priority=priority.lower(),
            max_combined_a=int(_float(self._option("select", "chargers_max_load_combined")) or 16),
            pv_power_w=_float(self._state(pv_properties.pv_total_entity_id(hass, entry))) or 0.0,
            grid_average_w=sum(self._grid_samples) / len(self._grid_samples) if self._grid_samples else None,
            battery_blocked=battery_blocked(hass, entry),
            battery_splits_cars=battery_hold_supported(hass),
            battery_target=_float(self._state(pv_properties.battery_nightly_target_entity_id(hass, entry))),
            evening_reserve=pv_properties.evening_reserve(hass, entry),
            battery_size_kwh=_float(self._state(pv_properties.battery_size_entity_id(hass, entry))),
            battery_max_charge_w=_float(
                self._state(pv_properties.battery_max_charge_effect_entity_id(hass, entry))
            ),
            battery_takes_sun=self._battery_takes_sun(tenants_first and battery_hold_supported(hass)),
            sun_sold=pv_properties.sun_sold_now(hass, entry, now),
        )

    def _battery_takes_sun(self, block_charges: bool) -> bool:
        """Issue #197: whether sun left over goes into the battery: not while
        a command charges it from the grid, sells from it or blocks its
        charging -- but with block_charges the block lets what the tenants
        don't use into it (#171)."""
        if pv_properties.is_off_grid(self.hass):
            return False
        command = self._state(pv_properties.battery_command_entity_id(self.hass, self.entry))
        if command == _COMMAND_BLOCK_CHARGING:
            return block_charges
        return command is None or not command.startswith(("charge_now_", "discharge_now_"))

    def _balance_attributes(self) -> dict:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self.entry.entry_id}_balance_data"
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        return dict(state.attributes) if state is not None else {}

    def _map_power(self, key: str) -> float | None:
        if key == ENTITY_KEY_BATTERY_POWER:
            return pv_properties.battery_power_w(self.hass, self.entry)
        entity_id = self.entry.options.get(CONF_ENTITY_MAP, {}).get(key)
        value = _float(self._state(entity_id))
        if value is None:
            return None
        return value * pv_properties.power_sign(self.entry, key)

    def _state(self, entity_id: str | None) -> str | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state is not None else None

    def _option(self, domain: str, suffix: str) -> str | None:
        entity_id = er.async_get(self.hass).async_get_entity_id(domain, DOMAIN, f"{self.entry.entry_id}_{suffix}")
        return self._state(entity_id)

    def _charger_entity_id(self, domain: str, charger_id: str, key: str) -> str | None:
        return er.async_get(self.hass).async_get_entity_id(
            domain, DOMAIN, f"{self.entry.entry_id}_{charger_id}_{key}"
        )

    def _own_entity_id(self, charger_id: str) -> str | None:
        return self._charger_entity_id("sensor", charger_id, "charger_command")


def battery_blocked(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Issue #200: why the house battery can't charge a car now
    (car_battery.BLOCK_*), or None."""
    if pv_properties.is_off_grid(hass):
        return car_battery.BLOCK_OFF_GRID
    if pv_properties.is_battery_mode_manual(hass, entry):
        return car_battery.BLOCK_MANUAL_MODE
    entity_id = pv_properties.battery_command_entity_id(hass, entry)
    command = hass.states.get(entity_id) if entity_id else None
    if command is not None and charge_level_pct(command.state) > 0:
        return car_battery.BLOCK_GRID_CHARGE
    soc_id = pv_properties.battery_soc_entity_id(hass, entry)
    soc = hass.states.get(soc_id) if soc_id else None
    value = _float(soc.state) if soc is not None else None
    if value is None:
        return car_battery.BLOCK_UNKNOWN
    if car_battery.stop_soc_range(value, pv_properties.battery_min_soc(hass, entry)) is None:
        return car_battery.BLOCK_LOW_SOC
    return None


def battery_offer(hass: HomeAssistant, entry: ConfigEntry, now: datetime) -> dict | None:
    """Issue #200, for the card: what the battery can give a car now -- the
    stop SoCs to pick from and the proposed one, the SoC the house needs
    until the next grid charge, the kWh of one SoC point, and whether a
    sale is still planned today. Only while PwMngt steers the chargers."""
    if not charger_properties.charger_control_on(hass, entry):
        return None
    blocked = battery_blocked(hass, entry)
    offer = {"blocked": blocked}

    def number(entity_id: str | None) -> float | None:
        state = hass.states.get(entity_id) if entity_id else None
        return _float(state.state) if state is not None else None

    soc = number(pv_properties.battery_soc_entity_id(hass, entry))
    limits = (
        car_battery.stop_soc_range(soc, pv_properties.battery_min_soc(hass, entry)) if soc is not None else None
    )
    if limits is None:
        return offer
    low, high = limits
    entity_id = pv_properties.battery_data_entity_id(hass, entry)
    data = hass.states.get(entity_id) if entity_id else None
    attributes = data.attributes if data is not None else {}
    need = _float(attributes.get("house_need_soc"))
    size = number(pv_properties.battery_size_entity_id(hass, entry))
    return {
        **offer,
        "soc": soc,
        "min_stop_soc": low,
        "max_stop_soc": high,
        # Unknown need: keep what the battery has as far as possible.
        "proposed_stop_soc": min(max(car_battery.round_up_soc(need), low), high) if need is not None else high,
        "house_need_soc": need,
        "kwh_per_point": round(size / 100 / pv_properties.battery_factor(hass, entry), 4) if size else None,
        "sale_ahead": any(hour >= now.hour for hour in attributes.get("sale_hours") or []),
    }


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _daily_km(option: str | None) -> int | None:
    """"Daily charge limit" in km -- None for "none" and "full"."""
    value = _float(option)
    return int(value) if value is not None else None


def _buffer(option: str | None) -> float:
    """A buffer select: "Not installed" (or nothing) means no buffer."""
    if option in (None, _BUFFER_NOT_INSTALLED):
        return 0.0
    return _float(option) or 0.0


class _StoredControl(ExtraStoredData):
    def __init__(self, data: dict) -> None:
        self._data = data

    def as_dict(self) -> dict:
        return self._data


class PwMngtChargerCommandSensor(RestoreEntity, SensorEntity):
    """Issue #193: the charger command -- sent to the charger by
    charger/control.py while "Charger control" is on (#199)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "charger_command"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [COMMAND_CHARGE, COMMAND_STOP]
    _attr_icon = "mdi:ev-station"
    _unrecorded_attributes = frozenset({"phones_to_pick", "battery_offer"})

    def __init__(self, entry: ConfigEntry, charger: dict, controller: ChargerCommandController) -> None:
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_charger_command"
        self._attr_device_info = charger_device_info(entry, charger)
        self._charger = charger
        self._controller = controller

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_data = await self.async_get_last_extra_data()
        if last_data is not None:
            self._controller.restore(self._charger["id"], last_data.as_dict())
        self.async_on_remove(
            self._controller.async_register(self._charger["id"], self._charger["name"], self._handle_update)
        )

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """The whole decision, kept over a restart (not shown)."""
        return _StoredControl(self._controller.stored_data(self._charger["id"]))

    @callback
    def _handle_update(self) -> None:
        from .car_charge_alert import shown_alert
        from .car_orders import waiting_orders

        control = self._controller.controls[self._charger["id"]]
        data = self._controller.trackers[self._charger["id"]].data
        until = self._controller.deferred_until.get(self._charger["id"])
        car = self._controller.cars.current_car(self._controller.entry, self._charger["id"])
        now = dt_util.now()
        self._attr_native_value = control.command
        if control.command == COMMAND_CHARGE and control.mode in ORDER_MODES:
            ordered_km = None if control.target_km is None else control.target_km - (data.km or 0)
            km_remaining = None if control.target_full else max(ordered_km or 0, 0)
        else:
            km_remaining = data.remaining
        self._attr_extra_state_attributes = {
            "current_a": control.current_a,
            "phases": control.phases,
            "mode": control.mode,
            "reason": control.reason,
            "stage": control.stage,
            # When a stop's hold ends and a new start may come -- for the
            # card's "Stopped - new start from 12:09" (Claus 2026-12-17).
            "stop_hold_until": (
                (control.stage_since + STOP_HOLD).isoformat()
                if control.stage == STAGE_STOPPED and control.stage_since is not None
                else None
            ),
            "km_remaining": km_remaining,
            "charge_now_km": control.now_km,
            "charge_now_full": control.now_full,
            "charge_tonight_km": control.tonight_km,
            "charge_tonight_full": control.tonight_full,
            # Issue #217: the car an order waits for while it is away,
            # whether it was kept when that car was unplugged -- not just
            # placed with no car there (Claus 2026-12-27) -- and the orders
            # waiting for cars no charger shows.
            "charge_tonight_car": (
                car.name if car is not None and has_tonight_order(control) and data.state == STATE_NO_CAR else None
            ),
            "charge_tonight_kept": tonight_kept(control),
            "waiting_orders": waiting_orders(self._controller.entry),
            # Issue #198, for the card: when the night's charge runs.
            "charge_tonight_way": control.tonight_way if control.tonight_full else None,
            "charge_tonight_ready_by": (
                control.tonight_end_hour
                if control.tonight_km is not None or (control.tonight_full and control.tonight_way == WAY_CHEAPEST)
                else None
            ),
            # Why the night's charge starts at midnight, when it wasn't chosen.
            "charge_tonight_from_midnight": self._controller.planner.midnight_reason(self._charger["id"]),
            "charge_tonight_waits_for_prices": self._controller.planner.waits_for_prices(self._charger["id"]),
            "charge_tonight_periods": self._controller.planner.followed_periods(self._charger["id"]),
            "car_phases": control.car_phases,
            "car_full": control.car_full,
            "phase_attempts": control.phase_attempts,
            "last_phases": control.last_phases,
            "deferred_until": until.isoformat() if until else None,
            # Issue #196: the house phase each charger phase is learned to
            # be on, e.g. {"P1": "L2"}.
            "house_phases": {
                f"P{cp + 1}": phase_name(hp)
                for cp, hp in sorted(self._controller.learners[self._charger["id"]].house_phase.items())
            }
            or None,
            # For the card: what the charger's max sale price is held against.
            "sale_price": hub_properties.sale_price_now(self.hass, now)[0],
            "battery_reserve": self._controller.battery_reserve,
            "sun_sold": self._controller.sun_sold,
            # For the card: the car's "Charge period" includes the coming night.
            "daily_tonight": (
                daily_tonight(now, car.charge_period == CAR_PERIOD_EVERY_DAY) if car else None
            ),
            "daily_off": daily_off(control, now),
            # Issue #200: "Charge now" with the house battery.
            "battery_way": control.battery_way,
            "battery_stop_soc": control.battery_stop_soc,
            "battery_note": control.battery_note,
            "battery_offer": battery_offer(self.hass, self._controller.entry, now),
            # Issue #229, for the card: the car didn't charge as planned, and
            # -- until the user has chosen -- the phones that can be told.
            "charge_alert": shown_alert(control),
            "phones_to_pick": (
                phones(self.hass)
                if picked_phones(self._controller.entry) is None
                and charger_properties.charger_control_on(self.hass, self._controller.entry)
                else None
            ),
        }
        self.async_write_ha_state()
