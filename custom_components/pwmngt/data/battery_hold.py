"""Battery hold: keeps a Growatt battery at battery_data's minimum SoC by
switching battery_command to "hold_min_soc" and publishing the power the
inverter should deliver to the house meanwhile ("Battery hold power").

Port of Claus's Node-RED function '"Lås" batteri - growatt' (tab
"Batteri styring NY", export 28-10-2026), written for his Growatt WIT,
which can't hold a minimum SoC on its own. The hold engages at once when
SoC is below the limit, and at the limit only once the battery has kept
discharging for a while; it releases again when SoC is HYSTERESIS points
above the limit. Meanwhile the inverter runs normal Load First.

PwMngt never talks to the inverter itself (Claus, 2026-10-28): where
Node-RED called growatt_modbus.set_battery_mode and number.set_value on
the remote power, this module only writes its own entities. Claus's own
Node-RED translates them, the same way his "Lad nu - Growatt" translates
the charge_now_* commands:
- battery_command changes TO "hold_min_soc" or "block_charging":
  set_battery_mode "discharge".
- battery_command changes FROM those two to anything else:
  set_battery_mode "release" and remote power 0. Between the two: nothing.
- Battery hold power changes to a number while battery_command is one of
  them: remote power = -round(W / W per Growatt-%). Battery hold power
  has its target already when either starts (issue #31) -- written before
  the command, so the translator starts with it rather than at 1 %.

"Bloker ladning" (issue #28, new in PwMngt -- Claus's Kostal blocks
charging through relays, a Growatt has no such input, and its VPP Charge
Cutoff SOC only accepts 70-100 %): while battery_command is
"block_charging", Battery hold power is max(house, PV - margin) -- PV
covers the house, the surplus is exported, the battery doesn't charge
(beyond a little, issue #30: the margin covers the inverter's DC/AC loss,
which would otherwise come out of the battery -- it starts at 8 % of PV,
at least 300 W, and is corrected from Battery power towards a ~100 W
charge, half the error per minute; only the power target moves, so no
EEPROM writes are added), and a house above PV is
covered by the battery as usual. At or below battery_data's minimum SoC
it is PV - margin alone: the battery idles. Same deadband and cooldown
as the hold, so a sudden PV drop can let the battery export a little for
up to the cooldown before the power follows.

Zero export while tenants are prioritized (issue #171, new in PwMngt --
Claus's Node-RED has no counterpart): while battery_command is
"block_charging", the wizard's "Prioritize tenants" boolean is "on" and
the optional "Main meter power" field (the property's main board, #152) is
picked, the block aims for 0 W export at the main meter instead of
max(house, PV - margin): the inverter puts out what the house and the
tenants behind the main meter use, and the rest of the PV charges the
battery rather than being exported at a low sale price. It is a feedback
loop on the main meter (positive = buying, via power_sign()): once the
last power write has settled (_BLOCK_SETTLE_SECONDS), the target is the
power last written plus the main meter's power -- an export lowers it, a
purchase raises it -- between 0 and the normal block target, which it
also never exceeds between corrections (a PV drop then never makes the
battery cover the tenants). Only the power moves, so no EEPROM writes are
added, and the deadbands still limit the power writes. The loss margin's
learning (issue #30) pauses meanwhile -- the battery charges on purpose.
At _FULL_SOC and above, or while the main meter can't be read, the block
works as before. The sell decision's own block (the boolean "off") is
unchanged: it exports on purpose, while the price is high.

Car charging (issue #33, new in PwMngt -- the battery must never cover a
car charge, any time of day, Claus 2026-11-04): while a charger charges a
car (charger_properties.car_charging()), SoC is above the limit and the
battery has discharged for 80 s in a row (Claus 2026-11-10: a car charged
on PV surplus mustn't lock the battery -- the battery covering it is what
counts, whether the charge is manual or not), the
hold is on with Battery hold power = max(House Consumption minus the car,
PV minus the loss margin) -- PV goes to the house and the car, the battery
covers at most the house's own deficit, the grid the rest. Behind today's
charge curve (battery_data's behind_charge_curve) the PV surplus charges
the battery first: the power is the house without the car. At or below
the limit the normal rules apply. The minimum switch time also
applies here, so a car charge costs at most the hold's usual two EEPROM
writes per hold. The hold lets go again once PV has covered the house and
the car with 300 W to spare for 2 minutes -- the surplus then charges the
battery. Following the car's power only moves the remote power. A charger
without a power sensor: the battery idles (0 W). A Kostal can't be steered
like this -- data/battery_data.py holds its SoC instead.

Only created on an install with growatt_modbus' "House Consumption" sensor
(battery_hold_supported()) -- an inverter that holds its minimum SoC
itself (e.g. Kostal) gets battery_data written to it instead (issue #1).

Node-RED sensor -> PwMngt:

| Node-RED                                   | PwMngt                                           |
|--------------------------------------------|--------------------------------------------------|
| sensor.pv_battery_status (state, the limit) | battery_data (data/battery_data.py)              |
| sensor.batteri_soc                         | Battery SoC field                                |
| sensor.growatt_solar_solar_total_power     | pv_total (PV1 + PV2 + PV3)                       |
| sensor.growatt_load_house_consumption      | growatt_modbus "House Consumption" (auto-detected) |
| sensor.batteri_effekt                      | Battery power field, via pv_properties.power_sign() |
| select.pv_batteri_styring                  | battery_command (read; "hold_min_soc"/"internal" written) |
| output 1, growatt_modbus.set_battery_mode  | battery_command -> Claus's Node-RED translator   |
| output 2, number.set_value (remote power)  | battery_hold_power (W) -> Claus's Node-RED translator |
| node.status text                           | the "status" attribute                           |

Deliberate differences from Node-RED (agreed with Claus, issue #12):
- The minimum time between switches (10 min) also applies when the hold
  starts, not only when it releases. Node-RED could start and stop every
  quarter of an hour when the limit hovers around 10 % (20 % in winter).
- DIFF (Claus, 2026-11-24): the winter limit outside 06-17 is the
  battery's minimum SoC (select "Battery minimum SoC, calculation only",
  pv_properties.battery_min_soc()) + 10 points instead of a fixed 20 %.
  Node-RED's 20 is 10 above Claus's Growatt cutoff of 10 %; a battery set
  to stop at 20 % would otherwise never hold in winter.
- battery_command itself says whether the hold is active, instead of a
  remembered flag: the hold can't get stuck when another command (or the
  user) takes over -- the translator releases as soon as battery_command
  leaves "hold_min_soc", whoever changes it. Node-RED paused only for
  "Lad nu"; here every other command pauses it ("charge_now_*",
  "block_charging", "discharge_now_*" all outrank the hold), and the hold only
  ever writes battery_command while it is "internal" or "hold_min_soc".
- Paused while battery_mode is "manual", like the other battery_command
  writers (battery_charge_level.py, battery_sell_decision.py). Unlike
  them it releases its own "hold_min_soc" once when manual starts
  (Claus, 2026-11-01): left alone, the paused hold published 0 W, so the
  translator held the battery hard until auto was back.
- Power in W rather than Growatt-%: W per % depends on the inverter
  model, so the conversion lives in the translator. The deadbands are
  Node-RED's 2 / 1 Growatt-%, and one % is 1 % of the inverter's max AC
  output (issue #54) -- Node-RED's 150 W per % fits only Claus's 15 kW
  WIT. The PV device's "Solar inverter max AC output (kW)" sets it; at
  0 it falls back to 150 W.
- Winter (November-January) is read in Home Assistant's own time zone
  rather than a fixed Europe/Copenhagen.
- DIFF (issue #60, Claus 2026-11-09): the winter rule (hold only from a
  limit of minimum SoC + 10) only applies while the battery holds no grid-bought
  energy (battery_data's soc_grid). It is there so the battery doesn't
  go into a hard hold nearly every winter day over a little PV -- but
  the night charge now only charges what the evening (#50) and the
  expensive daytime hours (#59) need, so a limit of 16 % can be a grid
  charge: on 2026-11-09 the hold let go of it at 04:30 and the battery
  covered the house with it before 06:00.
- DIFF (issue #73, Claus 2026-11-13): 06-17 the winter limit is
  battery_data's evening reserve (floor + the evening's need 17-21,
  evening_reserve_soc()) instead of a fixed 20 %. #70/#71 set min_soc to
  that reserve in daytime, which on a big battery is often below 20 % --
  the fixed rule let go of exactly the energy saved for the evening. A
  little PV that doesn't reach the reserve still doesn't start a hard
  hold. Outside 06-17, or while the reserve is unknown, minimum SoC + 10.

New logic with no Node-RED counterpart (Claus, issue #14):
- The wait at the limit is 3 minutes, but 6 with 3 or more big PV shifts
  in the last hour (the PV big shifts last 60 min sensor) -- on a
  cloudy day a discharge is likely a passing cloud, and every hold costs
  two EEPROM writes.
- A wait starts when the battery discharges while SoC is AT the limit.
  During it, SoC dropping below the limit doesn't hold at once (Growatt
  reports whole percent, so 11.4 % can read 10 % at the first dip) --
  only 2 or more points below does.
- If the discharge stops during the wait with SoC below the limit, there
  is no hold: the inverter charges by itself. It holds once the
  discharge starts again (or SoC is 2 points below). SoC below the limit
  without a wait before it (e.g. the limit stepping up at 09:00) still
  holds at once, as in Node-RED.
- The worst case is 2 points below the limit, whatever the battery size
  -- a small battery reaches it within a few minutes, so its wait is
  shorter in practice.

Night standby (issue #48, Claus 2026-11-07): asked for 0 W in a hard
hold with no PV, the WIT takes its own consumption (~275 W) from the
battery -- 0.9 kWh of the grid charge in one night. A positive remote
power makes it import (tested: +1 % = ~175 W more from the grid), so the
hold publishes a negative power for what PV doesn't cover of the
inverter's standby, in whole 1 % steps rounded up (a little charge
rather than a discharge). The standby is learned from Battery power
while PV is ~0 and the last write has settled. Only the power moves, so
no EEPROM writes are added.

At the limit (issue #189, Claus 2026-12-14): Node-RED put out PV -
MARGIN_W once (0 W below LAV_PV_W = 1000 W) and never looked at the
battery, so it charged 300-900 W at the limit until SoC was a point
above it -- then the house emptied it again at full power, every 5-10
minutes. The hold now follows Battery power at the limit: it starts from
PV - MARGIN_W and moves the power in whole steps (1 Growatt-%) until the
battery charges 0-1 step, also below 1000 W of PV, as long as PV covers
the inverter's standby (the night's hard hold is unchanged, #48). One
point above the limit counts as at the limit too and aims for a
discharge of 0-1 step, which brings SoC back gently -- also without PV
(Claus 2026-12-14): the night's hard hold imports a whole step for the
inverter's standby (~50 W on his WIT), so the battery charges ~100 W to a
point above the limit, and there it now only covers the standby. Only
from two points above does the battery cover the house. Only the power moves, so
no EEPROM writes are added.

Straight to the hold (issue #64, Claus 2026-11-10): a grid charge or a
sale from the battery that ends at or below the limit sets
"hold_min_soc" itself (stop_command()) instead of "internal" -- the hold
then takes it over at once like a hold set by hand. Only a new
power (issue #228) instead of two EEPROM writes (release, then discharge
after the wait at the limit), and the battery doesn't cover the house below the limit
during that wait. A manual charge ends the same way (issue #219).

The tenants after 21:00 (issue #232, Claus 2026-12-27): in the hours
21-06 today's plan doesn't cover, the battery covers the tenants too
while there is enough for the house. A kWh saves the same for both, and
the house's own price rule is battery_data's minimum SoC, so the tenants
follow it: only above that. Enough for the house (tenants_spare_floor())
is its expected use until the next planned grid charge plus
_TENANTS_SPARE_HOURS hours, and a SoC the planned charge hours can still
bring to the night's target. When the house alone leaves the battery at
or above that target after the last planned hour, nothing is charged
again, so what the tenants take is the house's (issue #238, Claus
2026-12-30): then it keeps the target plus its use until 06:00. Without
a planned grid charge the energy is left for the house. A cover that runs
past 21:00 just goes on -- no EEPROM write.

Near full (issue #219, Claus 2026-12-24): Node-RED always released at
98 % (FULD_SOC), but after a charge to 100 % the limit itself is 98-100.
The hold then released and started again every 10 minutes, two EEPROM
writes each time, and the battery covered the house in between. It now
only releases above the limit (_release_soc()), also while PV covers the
house: with a full battery the inverter exports the surplus during the hold
too (issue #234, Claus's WIT 2026-12-28, 100 %: 2.0-2.3 kW out both before
and after a release), and a release lets the battery cover the house at the
next cloud.

Triggers (as Node-RED): every minute, and whenever PV total, battery_data
or battery_command changes -- plus battery_mode, for the manual pause.

A car charging from the battery (issue #200): that car counts as the house's
use, and only the other chargers are kept out of the battery; the tenants
aren't covered meanwhile. A car locked at its SoC is also held below the
winter limit -- otherwise it went on using the battery after its stop SoC.
"""

from __future__ import annotations

import logging
import math
import statistics
from collections import deque
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import event
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTITY_MAP,
    DEFAULT_BATTERY_MIN_SOC,
    ENTITY_KEY_BATTERY_SOC,
    ENTITY_KEY_MAIN_METER_POWER,
    GROWATT_MODBUS_HOUSE_CONSUMPTION,
    GROWATT_MODBUS_PLATFORM,
)
from ..devices import pv_device_info
from ..helpers.entity_registry_helper import find_entity_by_name
from ..helpers.state_helper import read_float_state
from ..helpers.time_average_helper import TimeAverage
from ..properties import charger_properties, pv_properties
from ..select import signal_set_battery_command
from .battery_car_room import share_of
from .battery_charge_decision import charge_room_pct, effective_max_charge
from .car_battery import granted, signal_car_battery
from .power_budget import get_budget

LOGGER = logging.getLogger(__name__)

COMMAND_HOLD = "hold_min_soc"  # New in PwMngt -- no Node-RED option.
COMMAND_BLOCK_CHARGING = "block_charging"  # Old: "Bloker ladning".
_COMMAND_INTERNAL = "internal"  # Old: "Intern".
# The commands Battery hold power carries a power for -- the translator
# runs both through the inverter's remote control (issue #28).
_POWER_COMMANDS = frozenset({COMMAND_HOLD, COMMAND_BLOCK_CHARGING})

# Node-RED's settings, same names translated.
_FLOOR_LIMIT = 10  # BUND: Growatt's lowest cutoff -- a limit at or below means no hold.
# VINTER_MIN (20 = Claus's cutoff 10 + 10): Nov-Jan, hold only from a limit
# this many points above the battery's minimum SoC (not grid energy, #60).
_WINTER_MARGIN_POINTS = 10
# Used until the caller passes the real limit (winter_min_limit()).
_DEFAULT_WINTER_LIMIT = DEFAULT_BATTERY_MIN_SOC + _WINTER_MARGIN_POINTS
_WINTER_MONTHS = (11, 12, 1)
# Issue #73: the hours the winter limit follows the evening reserve.
_WINTER_RESERVE_HOURS = range(6, 17)
_MARGIN_W = 300  # MARGIN_W: safety margin at the limit (clouds).
# Issue #30: under "Bloker ladning" the margin also covers the inverter's
# DC/AC loss, which grows with PV -- measured 2026-11-04 on Claus's WIT:
# ~3 % at 5.9 kW, ~4.6 % at 6.5 kW, ~7.8 % at 8.7 kW. The margin starts at
# this share of PV (at least _MARGIN_W) and is then corrected from the
# battery's own power -- see _block_margin().
_BLOCK_LOSS_SHARE = 0.08
# The correction aims for a small charge (W, negative = charging) and
# leaves it alone in this band -- the hold's own deadbands, so it doesn't
# add power writes for noise.
_BLOCK_AIM_W = -100.0
_BLOCK_BAND_W = (-300.0, 50.0)
# Only correct when the last power write has had time to show in Battery
# power (Growatt: ~20 s updates, up to ~45 s after a command), and at most
# this often. Half the error per step, so the slow loop doesn't swing.
_BLOCK_SETTLE_SECONDS = 60
_BLOCK_GAIN = 0.5
# The correction's range, as a share of PV on top of _BLOCK_LOSS_SHARE.
_BLOCK_CORRECTION_RANGE = (-_BLOCK_LOSS_SHARE, 0.07)
# Issue #189 (Claus 2026-12-14): at the limit the hold follows Battery
# power. It aims for a charge of half a step (whole steps are all the
# translator writes), and one point above the limit for a discharge of
# half a step, which brings SoC back gently. Only from two points above
# does the battery cover the house (STATUS_ABOVE_LIMIT).
_LIMIT_BAND_POINTS = 1
# Battery power this far outside the aimed step is left alone: right at
# half a step from the aim, noise would move the power a step back and
# forth every minute.
_LIMIT_NOISE_W = 50.0
# Issue #48: the inverter's own consumption covered from the grid in a
# hard hold -- start value and range.
_STANDBY_START_W = 275.0
_STANDBY_RANGE_W = (0.0, 600.0)
# Learned only with PV below this (night: Battery power is the standby
# minus the import) and after the last write has settled.
_STANDBY_LEARN_PV_W = 30.0
_STANDBY_LEARN_GAIN = 0.5
_FULL_SOC = 98  # FULD_SOC: above this, PV surplus may go to the grid.
_COOLDOWN_SECONDS = 30  # COOLDOWN_MS: the growatt_modbus lock per register.
# Issue #54: one Growatt-% in W is 1 % of the inverter's max AC output;
# this is Node-RED's value (Claus's 15 kW WIT), used while that isn't set.
_DEFAULT_STEP_W = 150.0
_DEADBAND_UP_STEPS = 2  # DEADBAND_OP: 2 Growatt-%.
_DEADBAND_DOWN_STEPS = 1  # DEADBAND_NED: 1 % -- quicker, to avoid discharging.
_HYSTERESIS = 5  # HYSTERESE: points above the limit before releasing.
_MIN_SWITCH_SECONDS = 10 * 60  # MIN_SKIFT_MS: spares the inverter's EEPROM.
_DISCHARGE_W = 100  # AFLAD_W: discharging above this counts as "drawing".
_DISCHARGE_SECONDS = 3 * 60  # AFLAD_TID_MS: at the limit, this long in a row.
# New (issue #14): with this many big PV shifts in the last hour (clouds),
# a discharge at the limit is likely a passing cloud -- wait longer.
_UNSTABLE_PV_SHIFTS = 3
_DISCHARGE_SECONDS_UNSTABLE = 6 * 60
# New (issue #14): while waiting, SoC this many points below the limit
# locks at once after all.
_WAIT_MAX_POINTS_BELOW = 2
# Issue #33 (Claus 2026-11-10): a car charging locks the battery only once
# it has discharged this long in a row -- a car charged on PV surplus
# doesn't need it. Growatt's Battery power comes every ~20 s, and the
# chargers' surplus control steps the car up 1-2 kW at a time, which the
# battery takes for one or two readings (25 of 51 discharges in 9 days
# while a car charged were 40 s or less); 80 s is four readings.
_CAR_DISCHARGE_SECONDS = 80
# ... and the car's hold lets go again once PV has covered the house and
# the car with this much to spare (W, exported) for this long.
_CAR_RELEASE_SURPLUS_W = 300
_CAR_RELEASE_SECONDS = 2 * 60

_RUN_INTERVAL_SECONDS = 60  # Node-RED inject "1 Minut".
# Issue #42: the house power is the median of this many House Consumption
# readings. growatt_modbus derives it from the inverter's own output and
# the grid, read at different moments: right after the hold power steps,
# it reads 0 or the whole output for one update. Followed as is, the hold
# power jumps with it, which makes the next reading jump -- it swung
# between 0 and 6 kW every ~30 s. A median of 3 drops those single
# readings and follows a real change after two updates.
_HOUSE_MEDIAN_READINGS = 3

# The "status" attribute (Node-RED's node.status text). Translated in
# strings.json under entity.sensor.battery_hold_power.state_attributes.
STATUS_INVALID_INPUT = "invalid_input"
STATUS_PAUSED_MANUAL = "paused_manual"
STATUS_PAUSED_OTHER_COMMAND = "paused_other_command"
STATUS_RELEASED_NO_LIMIT = "released_no_limit"
STATUS_RELEASED_WINTER = "released_winter"
STATUS_WAITING_DISCHARGE = "waiting_discharge"
STATUS_WAITING_BELOW_LIMIT = "waiting_below_limit"
STATUS_BELOW_LIMIT_NOT_DISCHARGING = "below_limit_not_discharging"
STATUS_AT_LIMIT = "at_limit"
STATUS_WAITING_MIN_SWITCH_TIME = "waiting_min_switch_time"
STATUS_HOLD_STARTED = "hold_started"
STATUS_RELEASED = "released"
STATUS_ABOVE_LIMIT = "above_limit"
STATUS_CATCHING_UP = "catching_up"
STATUS_HARD_HOLD_LOW_PV = "hard_hold_low_pv"
STATUS_HOLDING_AT_LIMIT = "holding_at_limit"
STATUS_NORMAL_OPERATION = "normal_operation"
STATUS_BLOCKING_CHARGE = "blocking_charge"
STATUS_BLOCKING_CHARGE_AT_LIMIT = "blocking_charge_at_limit"
# Issue #171: the block aims for 0 W export at the main meter.
STATUS_BLOCKING_CHARGE_ZERO_EXPORT = "blocking_charge_zero_export"
# Issue #48: the hold statuses at 0 W, where the grid covers the
# inverter's standby (_standby_import()).
_STANDBY_STATUSES = frozenset({STATUS_HARD_HOLD_LOW_PV, STATUS_CATCHING_UP})
STATUS_COVERING_HOUSE_CAR_CHARGING = "covering_house_car_charging"
STATUS_CAR_CHARGING_PV_TO_CAR = "car_charging_pv_to_car"
STATUS_CAR_CHARGING_PV_TO_BATTERY = "car_charging_pv_to_battery"
# Issue #33: the car charges on PV surplus -- the hold has let go.
STATUS_CAR_CHARGING_ON_SURPLUS = "car_charging_on_surplus"
# Issue #187: covering the tenants behind the main meter as well, and
# paused because the house's own reserve is reached.
STATUS_COVERING_TENANTS = "covering_tenants"
STATUS_TENANTS_PAUSED_HOUSE_RESERVE = "tenants_paused_house_reserve"

# Issue #187: the tenants are covered once they and the main meter have
# bought at least _TENANTS_START_W for _TENANTS_START_SECONDS (a start and a stop are the
# hold's EEPROM writes, so a kettle doesn't start it), and let go once
# they have used less than _TENANTS_STOP_W for _TENANTS_STOP_SECONDS.
# The cover pauses at the house's floor and starts again
# _TENANTS_FLOOR_HYSTERESIS points above it.
_TENANTS_START_W = 500.0
_TENANTS_START_SECONDS = 120
_TENANTS_STOP_W = 150.0
_TENANTS_STOP_SECONDS = 15 * 60
# Issue #227 (Claus 2026-12-26): once the tenants' hours are over the hold
# keeps running this long before it lets go -- battery_data's minimum SoC
# for the new hour comes a few seconds later (21:00:00 released at 20 %,
# 21:00:05 the limit was 27 %, the SoC: a new hold 10 minutes later).
_TENANTS_END_WAIT_SECONDS = 60
_TENANTS_FLOOR_HYSTERESIS = 2.0
# Issue #213: the cover goes by the average of the main meter, the tenants
# and the house over this long -- one run's interval. A load switching on
# and off about once a minute (an oven, a hob) otherwise hits the runs at
# the same point of its cycle every time: on 2026-12-19 the main meter read
# 0 W at every run and bought 2 kW in between.
_TENANTS_AVERAGE_SECONDS = 60
# Issue #187: the evening hours the battery always covers (#50) -- the
# house's floor while "Prioritize tenants" covers them on a day without
# a grid charged plan.
_TENANTS_DEFAULT_COVERED_HOURS = (17, 18, 19, 20)
# Issue #232 (Claus 2026-12-27): the hours the tenants are covered from what
# the house can spare, and the hours of the house's use kept on top.
_TENANTS_SPARE_FROM = 21
_TENANTS_SPARE_UNTIL = 6
_TENANTS_SPARE_HOURS = 2


@dataclass
class TenantsDay:
    """Issue #187: today's grid charged plan (Battery charge status's
    today_* attributes) -- the evening and daytime hours it covers from
    the battery."""

    covered_hours: list[int]
    day_hours: list[int]


def tenants_allowed(hour: int, day: TenantsDay | None, prioritize: bool) -> bool:
    """Issue #187 (Claus 2026-12-10): the battery covers the tenants as
    the grid charge it was charged with for them -- only on a day whose
    night charged from the grid, and only in the hours that plan covers
    from the battery (day_hours, covered_hours). A day without a grid
    charge leaves the PV in the battery for the house. "Prioritize
    tenants" (his own automation outside PwMngt) allows it at any hour.
    The house's floor applies either way."""
    if prioritize:
        return True
    if day is None:
        return False
    return hour in day.covered_hours or hour in day.day_hours


# The power never goes above the house plus the tenants plus this, so a
# main meter that lags can't make the battery export.
_TENANTS_CAP_MARGIN_W = 300.0

PwM_BATTERY_HOLD_SENSORS: list[SensorEntityDescription] = [
    # New in PwMngt -- Node-RED wrote this straight to
    # number.growatt_battery_remote_charge_and_discharge_power.
    SensorEntityDescription(
        key="battery_hold_power",
        name="Battery hold power",
        icon="mdi:battery-lock",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="W",
    ),
]


def battery_hold_supported(hass: HomeAssistant) -> bool:
    """Whether this install gets the hold: a Growatt read through
    growatt_modbus, recognized by its "House Consumption" sensor (the
    hold needs it). Looked up by (platform, name), never by entity_id."""
    return find_entity_by_name(hass, GROWATT_MODBUS_PLATFORM, GROWATT_MODBUS_HOUSE_CONSUMPTION) is not None


def winter_min_limit(hour: int, evening_reserve: float | None, battery_min_soc: float) -> float:
    """Issue #73: the lowest limit the hold keeps in winter (without grid
    energy) -- battery_data's evening reserve 06-17, else the battery's
    minimum SoC + 10 points (VINTER_MIN, relative so it follows the
    battery's own cutoff)."""
    if hour in _WINTER_RESERVE_HOURS and evening_reserve is not None:
        return evening_reserve
    return float(battery_min_soc + _WINTER_MARGIN_POINTS)


def read_winter_min_limit(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """winter_min_limit() for the current hour, read from Home Assistant."""
    return winter_min_limit(
        dt_util.now().hour,
        read_evening_reserve(hass, entry),
        pv_properties.battery_min_soc(hass, entry),
    )


def read_evening_reserve(hass: HomeAssistant, entry: ConfigEntry) -> float | None:
    """Issue #73: battery_data's evening_reserve (SoC %), or None."""
    entity_id = pv_properties.battery_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    try:
        value = state.attributes.get("evening_reserve") if state is not None else None
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def hold_engages(
    limit: float,
    soc: float,
    winter: bool,
    grid_energy: bool,
    winter_limit: float = _DEFAULT_WINTER_LIMIT,
) -> bool:
    """Whether the hold has a limit to keep (the same rules as
    calculate_battery_hold()) and SoC is at or below it."""
    if limit <= _FLOOR_LIMIT:
        return False
    if winter and limit < winter_limit and not grid_energy:
        return False
    return soc <= limit


def stop_command(
    hass: HomeAssistant, entry: ConfigEntry, soc: float | None, limit: float | None
) -> str:
    """The command a grid charge or a sale ends with (Claus 2026-11-10):
    "hold_min_soc" when the hold would take over anyway -- a Growatt, at
    or below battery_data's minimum SoC -- otherwise "internal". Straight
    to the hold is only a new power in the translator (issue #228) instead
    of two EEPROM writes (release, then discharge three minutes later, while
    the battery covered the house below the limit).

    Issue #171: "block_charging" while the "Prioritize tenants" boolean is
    on, on every inverter -- the block it set is back at once, and on a
    Growatt that is only a new power instead of two EEPROM writes (release,
    then discharge again)."""
    if pv_properties.sell_override_on(hass, entry):
        return COMMAND_BLOCK_CHARGING
    if (
        soc is None
        or limit is None
        or not battery_hold_supported(hass)
        or pv_properties.is_battery_mode_manual(hass, entry)
    ):
        return _COMMAND_INTERNAL
    entity_id = pv_properties.battery_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    try:
        grid_energy = bool(state and float(state.attributes.get("soc_grid") or 0) > 0)
    except (TypeError, ValueError):
        grid_energy = False
    now = dt_util.now()
    winter = now.month in _WINTER_MONTHS
    winter_limit = read_winter_min_limit(hass, entry)
    return (
        COMMAND_HOLD
        if hold_engages(limit, soc, winter, grid_energy, winter_limit)
        else _COMMAND_INTERNAL
    )


# ---------------------------------------------------------------------------
# Pure calculation -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


@dataclass
class BatteryHoldState:
    """What the hold remembers between runs (Node-RED: context
    "laas_state"). Times are epoch seconds; 0 = never."""

    # Whether battery_command was "hold_min_soc" after the last run -- to
    # notice someone else setting or leaving it in between.
    holding: bool = False
    # The power last published (W). None = the hold has just started and
    # the first write is still due (Node-RED: sidst_pct = -1).
    power_w: float | None = 0.0
    last_write: float = 0.0
    last_switch: float = 0.0
    discharge_start: float = 0.0
    # The current discharge began while SoC was AT the limit -- a dip below
    # it doesn't lock before the wait is over (issue #14).
    waiting: bool = False
    # A wait ended without a hold (the discharge stopped) with SoC below
    # the limit: no hold unless the discharge starts again (issue #14).
    held_off_below: bool = False
    # Whether battery_command was "block_charging" after the last run
    # (issue #28) -- to force the first power write when it starts.
    blocking: bool = False
    # Issue #30: the learned correction of the block's loss margin (share
    # of PV), kept between blocks, and when it was last changed.
    block_correction: float = 0.0
    last_block_correction: float = 0.0
    # Issue #48: the inverter's learned standby consumption (W), and when
    # it was last learned.
    standby_w: float = _STANDBY_START_W
    last_standby_learn: float = 0.0
    # Issue #33: since when PV has covered the house and the car with
    # _CAR_RELEASE_SURPLUS_W to spare during a car's hold; 0 = not now.
    car_surplus_start: float = 0.0
    # Issue #187: the hold covers the tenants now, and since when they
    # have used above _TENANTS_START_W / below _TENANTS_STOP_W (0 = not now).
    tenants_covering: bool = False
    tenants_high_start: float = 0.0
    tenants_low_start: float = 0.0
    # Issue #227: since when the tenants' hours are over while the hold
    # waits for the new hour's minimum SoC; 0 = not waiting.
    tenants_end_start: float = 0.0
    # Issue #189: the last run's power came from the limit's feedback loop
    # -- otherwise the loop starts over from its start target. Not restored
    # (a restart starts it over too).
    limit_loop: bool = False
    # Issue #189 (Claus 2026-12-15): the SoC came down from above the
    # band (above_limit) and hasn't reached the limit since -- one point
    # above, the battery then covers the house down to the limit instead
    # of the gentle discharge meant for a rise from the limit.
    from_above: bool = False


@dataclass
class BatteryHoldInputs:
    limit: float | None  # battery_data's min SoC (%).
    soc: float | None
    pv_power: float | None
    house_power: float | None
    battery_power: float | None  # Normalized: positive = discharging.
    battery_command: str | None
    battery_mode_manual: bool
    now: float  # Epoch seconds.
    winter: bool
    # Issue #60: battery_data's soc_grid > 0 -- the battery holds
    # grid-bought energy, which the winter rule doesn't release.
    grid_energy: bool = False
    # Issue #73: the lowest limit kept in winter (winter_min_limit()).
    winter_limit: float = _DEFAULT_WINTER_LIMIT
    pv_big_shifts: int = 0  # The PV big shifts last 60 min sensor.
    # Issue #33: a car is charging, and with how much (W; None = unknown,
    # the charger has no power sensor).
    car_charging: bool = False
    car_power_w: float | None = None
    # Issue #200: a car holds the battery at its SoC (battery_data's
    # car_lock) -- also below the winter limit, or a car that had used the
    # battery down to its stop SoC would go on using it.
    car_locked: bool = False
    # battery_data's behind_charge_curve: the PV surplus goes to the
    # battery first while a car charges.
    behind_charge_curve: bool = False
    # Issue #54: one Growatt-% in W -- the deadbands and the standby steps.
    step_w: float = _DEFAULT_STEP_W
    # Issue #171: the "Prioritize tenants" boolean is on, and the main
    # meter's power (W, positive = buying; None = no field or unreadable).
    sell_override: bool = False
    main_meter_power: float | None = None
    # Issue #187: "Cover tenants from battery" (pv_properties.
    # tenants_cover_on()), the tenants' power (W, Tenants power) and the
    # house's floor (SoC %, tenants_house_floor()) -- the battery covers
    # the tenants only above it. Issue #213: the tenants', the main meter's
    # and the house's power are averages over _TENANTS_AVERAGE_SECONDS.
    tenants_cover: bool = False
    tenants_power: float | None = None
    tenants_floor: float | None = None
    # Issue #232: that floor is tenants_spare_floor().
    tenants_spare: bool = False
    main_meter_average: float | None = None
    house_average: float | None = None


@dataclass
class BatteryHoldResult:
    state: BatteryHoldState
    command: str | None  # battery_command to write, None = leave it.
    status: str
    active: bool
    target_power_w: float | None  # Before deadband/cooldown.


def _release_soc(limit: float) -> float:
    """The SoC (%) the hold releases at: _HYSTERESIS points above the
    limit, at _FULL_SOC at the latest -- but always above the limit (issue
    #219), so a limit of 98-100 doesn't release what it must hold."""
    return min(limit + _HYSTERESIS, max(_FULL_SOC, limit + 1))


def _block_margin(st: BatteryHoldState, inputs: BatteryHoldInputs, feedback: bool) -> float:
    """The loss margin (W) under "Bloker ladning" (issue #30): the larger of
    _MARGIN_W and (_BLOCK_LOSS_SHARE + the learned correction) of PV.

    With feedback, once the last power write has settled, the correction
    moves half-way towards a small charge (_BLOCK_AIM_W) when Battery power
    is outside _BLOCK_BAND_W: discharging means the margin is too small,
    charging more than ~300 W that it is too large. It only changes the
    power target, so it never adds an EEPROM write (only set_battery_mode
    is stored) and the deadbands still limit the power writes."""
    pv_power = inputs.pv_power or 0.0
    now = inputs.now
    if (
        feedback
        and pv_power > 0
        and inputs.battery_power is not None
        and now - st.last_write >= _BLOCK_SETTLE_SECONDS
        and now - st.last_block_correction >= _BLOCK_SETTLE_SECONDS
        and not _BLOCK_BAND_W[0] <= inputs.battery_power <= _BLOCK_BAND_W[1]
    ):
        step_w = (inputs.battery_power - _BLOCK_AIM_W) * _BLOCK_GAIN
        low, high = _BLOCK_CORRECTION_RANGE
        st.block_correction = min(max(st.block_correction + step_w / pv_power, low), high)
        st.last_block_correction = now
    return max(_MARGIN_W, pv_power * (_BLOCK_LOSS_SHARE + st.block_correction))


def _publish_power(
    st: BatteryHoldState, target: float, inputs: BatteryHoldInputs, fine: bool = False
) -> float:
    """Move st.power_w (the published power) towards target, behind the
    deadband and the cooldown. Returns the rounded target.

    fine (issue #189): the limit's feedback loop moves in whole steps and
    only when Battery power is off its aim, so any step is due (half a
    step, since the last power written needn't be a whole step)."""
    now = inputs.now
    target = float(round(target))
    # Deadband: quick when the output goes DOWN (towards 0), slower UP.
    if st.power_w is None:
        due = True
    elif fine:
        due = abs(target - st.power_w) >= inputs.step_w / 2
    else:
        difference = target - st.power_w
        steps = _DEADBAND_DOWN_STEPS if difference < 0 else _DEADBAND_UP_STEPS
        due = abs(difference) >= steps * inputs.step_w
    if due and now - st.last_write >= _COOLDOWN_SECONDS:
        st.power_w = target
        st.last_write = now
    return target


def _start_power(st: BatteryHoldState, target: float, inputs: BatteryHoldInputs) -> float:
    """Publish target at once when the hold or the block starts (issue
    #31): the start writes the inverter's remote power anyway, so the lock
    starts now -- later changes wait out the cooldown as usual."""
    target = float(round(target))
    st.power_w = target
    st.last_write = inputs.now
    return target


def _zero_export_target(
    st: BatteryHoldState, inputs: BatteryHoldInputs, cap: float, starting: bool
) -> float:
    """Issue #171: the power (W) that brings the main meter to 0 W --
    the power last written plus the main meter's power (an export lowers
    it), once that write has settled; in between the power last written.
    Never above cap (the normal block target) nor below 0 (a negative
    power would charge the battery from the grid)."""
    if starting or st.power_w is None:
        # The block's first write: the normal target, corrected once settled.
        return cap
    target = st.power_w
    if inputs.now - st.last_write >= _BLOCK_SETTLE_SECONDS:
        target += inputs.main_meter_power
    return min(max(target, 0.0), cap)


def _car_target(st: BatteryHoldState, inputs: BatteryHoldInputs, starting: bool) -> tuple[float, str]:
    """Issue #33: the power (W) and status while a car charges -- the
    battery never covers the car (Claus, 2026-11-04).

    House Consumption includes the charger, so the house alone is house
    minus the car (unknown car power: 0, the battery idles). PV goes to
    the house and the car first: the inverter puts out all of it (minus
    the DC/AC loss margin of "Bloker ladning", issue #30), the battery
    covers at most the house's own deficit, the grid the rest of the car.
    Behind today's charge curve the surplus charges the battery instead,
    so the evening target is still reached, and the grid covers the car."""
    house_power, pv_power = inputs.house_power, inputs.pv_power
    house_only = (
        max(0.0, house_power - inputs.car_power_w) if inputs.car_power_w is not None else 0.0
    )
    if pv_power <= 0:
        return house_only, STATUS_COVERING_HOUSE_CAR_CHARGING
    if inputs.behind_charge_curve:
        return house_only, STATUS_CAR_CHARGING_PV_TO_BATTERY
    # Battery power only says something about the loss while PV alone sets
    # the target (see _block_margin()).
    feedback = pv_power - _MARGIN_W > house_only and not starting
    pv_out = max(0.0, pv_power - _block_margin(st, inputs, feedback))
    return max(house_only, pv_out), STATUS_CAR_CHARGING_PV_TO_CAR


def _standby_import(st: BatteryHoldState, inputs: BatteryHoldInputs, learn: bool) -> float:
    """Issue #48: the power (W, negative = import) that covers what PV
    doesn't of the inverter's standby in a hard hold -- whole steps of
    inputs.step_w (1 Growatt-%), rounded up. With learn, the standby is first corrected half-way
    towards Battery power minus what was last published (night only)."""
    now = inputs.now
    if (
        learn
        and st.power_w is not None
        and (inputs.pv_power or 0.0) < _STANDBY_LEARN_PV_W
        and inputs.battery_power is not None
        and now - st.last_write >= _BLOCK_SETTLE_SECONDS
        and now - st.last_standby_learn >= _BLOCK_SETTLE_SECONDS
    ):
        # Battery power = standby - import, and import = -power_w.
        measured = inputs.battery_power - st.power_w
        low, high = _STANDBY_RANGE_W
        st.standby_w = min(max(st.standby_w + (measured - st.standby_w) * _STANDBY_LEARN_GAIN, low), high)
        st.last_standby_learn = now
    missing = st.standby_w - (inputs.pv_power or 0.0)
    if missing <= 0:
        return 0.0
    return -math.ceil(missing / inputs.step_w) * inputs.step_w


def _hold_target(
    soc: float,
    limit: float,
    pv_power: float,
    house_power: float,
    standby_w: float,
    from_above: bool = False,
) -> tuple[float, str]:
    """The power (W) and status while the hold is active. At the limit
    (and one point above it, issue #189) the power is only the start of
    _limit_loop_target(). from_above: one point above counts as above the
    band (see BatteryHoldState.from_above)."""
    if soc > limit + _LIMIT_BAND_POINTS or (from_above and soc > limit):
        # Within the hysteresis: the battery may discharge down to the limit.
        target = max(house_power, pv_power) if soc >= _FULL_SOC else house_power
        return target, STATUS_ABOVE_LIMIT
    if soc < limit:
        # Below the limit: all PV into the battery, the grid covers the house.
        return 0.0, STATUS_CATCHING_UP
    if soc > limit:
        # One point above (Claus 2026-12-14, also without PV): PV covers the
        # house as far as it reaches, and the loop lets the battery cover
        # little more than the inverter's standby -- back to the limit
        # gently instead of at the house's full power.
        return max(0.0, min(house_power, pv_power)), STATUS_HOLDING_AT_LIMIT
    if pv_power <= standby_w:
        # At the limit with (next to) no PV: hard hold.
        return 0.0, STATUS_HARD_HOLD_LOW_PV
    # At the limit: PV covers the house as far as it reaches, minus a margin.
    return max(0.0, min(house_power, pv_power - _MARGIN_W)), STATUS_HOLDING_AT_LIMIT


def _limit_loop_target(
    st: BatteryHoldState, inputs: BatteryHoldInputs, start_target: float, above: bool, in_loop: bool
) -> float:
    """Issue #189 (Claus 2026-12-14): the power (W) at the limit, corrected
    from Battery power. Node-RED set PV - MARGIN_W once (0 W below LAV_PV_W)
    and never looked at the battery, which then charged 300-900 W until SoC
    was a point above the limit and the house emptied it again at full
    power -- every 5-10 minutes.

    The loop starts from start_target (in_loop: the last run's power came
    from the loop too) and, once the last write has shown in
    Battery power, moves the power in whole steps (1 Growatt-%, all the
    translator writes) until the battery charges 0-1 step at the limit, or
    discharges 0-1 step one point above it (give or take _LIMIT_NOISE_W). A discharge at the limit is
    corrected after the cooldown alone. Between minus the inverter's standby
    (an import, as in the night's hard hold, #48) and the house's power."""
    step = inputs.step_w
    aim = -step / 2 if above else step / 2  # Charging (W), positive = into the battery.
    if not in_loop or st.power_w is None or inputs.battery_power is None:
        target = start_target
    else:
        target = round(st.power_w / step) * step
        charge = -inputs.battery_power
        low_charge, high_charge = aim - step / 2 - _LIMIT_NOISE_W, aim + step / 2 + _LIMIT_NOISE_W
        settle = _COOLDOWN_SECONDS if charge < low_charge else _BLOCK_SETTLE_SECONDS
        if not low_charge <= charge <= high_charge and inputs.now - st.last_write >= settle:
            target += round((charge - aim) / step) * step
    low = -math.ceil(st.standby_w / step) * step
    return min(max(target, low), max(inputs.house_power, 0.0))


def tenants_house_floor(
    limit: float,
    hour: int,
    minute: int,
    house_hourly: dict[int, float],
    covered_hours: list[int],
    next_charge_hour: int | None,
    battery_min_soc: float,
    battery_size: float,
    battery_factor: float,
) -> float | None:
    """Issue #187 (Claus 2026-12-10, the house first): the SoC (%) the
    battery keeps for the house alone -- battery_data's minimum SoC, and
    17-24 at least the battery's minimum plus the house's own use in the
    rest of the evening hours today's plan covers from the battery
    (covered_hours, before the next planned grid charge) times
    battery_factor. Only those hours (Claus 2026-12-10): the plan charged
    the house for them and the tenants on top, so a floor over the whole
    night was above the charge and the tenants were never covered. 06-17
    battery_data's day floors already keep the evening's reserve, and
    after the covered hours the house has no planned reserve left.
    house_hourly: the house's kWh for each hour (consumption_data, without
    the tenants). None without a battery size."""
    if battery_size <= 0:
        return None
    if hour < 17:
        return limit
    hours = sorted(
        h
        for h in set(covered_hours)
        if hour <= h < 24 and (next_charge_hour is None or next_charge_hour < hour or h < next_charge_hour)
    )
    kwh = sum(house_hourly.get(h, 0.0) for h in hours)
    if hours and hours[0] == hour:
        # Only the rest of the current hour.
        kwh -= house_hourly.get(hour, 0.0) * minute / 60
    floor = battery_min_soc + math.ceil(max(kwh, 0.0) * battery_factor / battery_size * 100)
    return max(limit, min(floor, _FULL_SOC))


def tenants_spare_floor(
    hour: int,
    minute: int,
    house_hourly: dict[int, float],
    charge_hours: list[int],
    charge_room: float,
    charge_target: float,
    battery_min_soc: float,
    battery_size: float,
    battery_factor: float,
    soc: float | None = None,
) -> float | None:
    """Issue #232: the SoC (%) the battery keeps for the house alone 21-06
    outside the hours today's plan covers -- the higher of
    - tonight: the battery's minimum plus the house's expected use until the
      next planned grid charge and _TENANTS_SPARE_HOURS hours more, for an
      evening above the average.
    - tomorrow: the SoC from which charge_room (the points the planned
      charge hours give) still reaches charge_target, after the house's use
      until the charge.
    - issue #238, when soc is so high that the house alone doesn't bring it
      below charge_target by the end of the last planned hour (no charge
      then, so nothing the tenants take is filled up again): charge_target
      plus the house's use until 06:00.
    charge_hours: the planned hours after this one, in time order. None
    without any (the energy is the house's), or without a battery size."""
    if battery_size <= 0 or not charge_hours:
        return None
    this_hour = house_hourly.get(hour, 0.0)

    def house_until(end: int) -> float:
        """The house's kWh from now until the hour `end` starts."""
        kwh = this_hour * (1 - minute / 60)
        current = (hour + 1) % 24
        while current != end:
            kwh += house_hourly.get(current, 0.0)
            current = (current + 1) % 24
        return kwh

    kwh = house_until(charge_hours[0])
    to_points = battery_factor / battery_size * 100
    tonight = battery_min_soc + (kwh + _TENANTS_SPARE_HOURS * this_hour) * to_points
    tomorrow = charge_target - charge_room + kwh * to_points
    floor = max(tonight, tomorrow)
    if soc is not None and soc - house_until((charge_hours[-1] + 1) % 24) * to_points >= charge_target:
        floor = max(floor, charge_target + house_until(_TENANTS_SPARE_UNTIL) * to_points)
    return float(math.ceil(floor))


def _tenants_target(st: BatteryHoldState, inputs: BatteryHoldInputs, starting: bool) -> float:
    """Issue #187: the power (W) that brings the main meter to 0 W -- the
    house and the tenants -- like #171's _zero_export_target(): the power
    last written plus the main meter's power once that write has settled.
    Between 0 and the house plus the tenants plus a margin. All of them
    averages (issue #213): a load that switches on and off is covered by
    its average, so the main meter buys and sells around 0 W."""
    house_power = inputs.house_average or 0.0
    cap = house_power + max(inputs.tenants_power or 0.0, 0.0) + _TENANTS_CAP_MARGIN_W
    if starting or st.power_w is None:
        return max(0.0, cap - _TENANTS_CAP_MARGIN_W)
    target = st.power_w
    if inputs.now - st.last_write >= _BLOCK_SETTLE_SECONDS:
        target += inputs.main_meter_average or 0.0
    target = min(max(target, 0.0), cap)
    if (inputs.soc or 0.0) >= _FULL_SOC:
        # A full battery can't take the PV surplus: export it, as the
        # inverter's own control would.
        target = max(target, inputs.pv_power or 0.0)
    return target


def _tenants_wanted(
    st: BatteryHoldState, inputs: BatteryHoldInputs, soc: float, limit: float, active: bool
) -> tuple[bool, bool]:
    """Issue #187: (cover the tenants now, paused at the house's floor).
    Updates the tenants' timers in st. With the hold already active
    (hold_min_soc), covering them is only a new remote power, no EEPROM
    write -- so it starts at once when the tenants use above
    _TENANTS_STOP_W (issue #227: 400 W at 17:00 and 800 W five minutes later
    still cost a release and a new start at _TENANTS_START_W), instead of the hold letting go first and waiting
    _MIN_SWITCH_SECONDS to start again (Claus 2026-12-11: the day hold let
    go at 17:00 and the tenants waited until 17:10, at two writes). The
    averages matter here too (issue #213): the two meters behind Tenants
    power report at different moments, so a single reading dips below 0."""
    now = inputs.now
    usable = (
        inputs.tenants_cover
        and inputs.tenants_power is not None
        and inputs.tenants_floor is not None
        and inputs.main_meter_average is not None
        and not inputs.car_charging
    )
    if not usable:
        st.tenants_high_start = 0.0
        st.tenants_low_start = 0.0
        return False, False
    tenants_power = inputs.tenants_power
    # Starting needs the main meter to buy as well -- tenants covered by
    # the PV surplus already need nothing from the battery.
    if min(tenants_power, inputs.main_meter_average) >= _TENANTS_START_W:
        st.tenants_high_start = st.tenants_high_start or now
    else:
        st.tenants_high_start = 0.0
    if tenants_power < _TENANTS_STOP_W:
        st.tenants_low_start = st.tenants_low_start or now
    else:
        st.tenants_low_start = 0.0
    floor = max(limit, inputs.tenants_floor)
    if st.tenants_covering:
        if soc <= floor:
            return False, True
        quiet = st.tenants_low_start and now - st.tenants_low_start >= _TENANTS_STOP_SECONDS
        return not quiet, False
    busy = (
        tenants_power >= _TENANTS_STOP_W
        if active
        else st.tenants_high_start and now - st.tenants_high_start >= _TENANTS_START_SECONDS
    )
    if not busy:
        return False, False
    if soc < floor + _TENANTS_FLOOR_HYSTERESIS:
        return False, True
    return True, False


def calculate_battery_hold(state: BatteryHoldState, inputs: BatteryHoldInputs) -> BatteryHoldResult:
    """One run of '"Lås" batteri - growatt' -- see the module docstring
    for what differs from Node-RED."""
    numbers = (inputs.limit, inputs.soc, inputs.pv_power, inputs.house_power, inputs.battery_power)
    if any(value is None for value in numbers) or not inputs.battery_command:
        # Node-RED: "Ugyldigt input - intet ændret".
        return BatteryHoldResult(
            state, None, STATUS_INVALID_INPUT, inputs.battery_command in _POWER_COMMANDS, None
        )

    limit, soc, pv_power, house_power = inputs.limit, inputs.soc, inputs.pv_power, inputs.house_power
    now = inputs.now
    st = replace(state)
    # Issue #189: set again below only when this run's power comes from it.
    in_limit_loop, st.limit_loop = st.limit_loop, False
    if soc is not None and limit is not None:
        if soc > limit + _LIMIT_BAND_POINTS:
            st.from_above = True
        elif soc <= limit:
            st.from_above = False

    if inputs.battery_command == COMMAND_BLOCK_CHARGING:
        # Issue #28: "Bloker ladning" through the same remote control as
        # the hold -- a command like "Lad nu", so it applies in manual
        # mode too. The hold's own bookkeeping starts over afterwards.
        st.holding = False
        st.tenants_covering = False
        st.tenants_end_start = 0.0
        st.discharge_start = 0.0
        st.waiting = False
        st.held_off_below = False
        st.last_switch = 0.0  # May hold at once when the block ends.
        starting = not st.blocking
        st.blocking = True
        # PV total is the strings' DC power, the remote power the inverter's
        # AC output: asked for exactly PV, it takes its conversion loss
        # from the battery (~200 W at 5.9 kW, ~375 W at 8.7 kW, Claus
        # 2026-11-04, issue #30). The margin covers it: the battery may then
        # charge a little, but never exports.
        # Battery power only says something about the loss while the
        # target is PV alone -- with a house above PV the battery is meant
        # to discharge.
        # Issue #171: tenants prioritized -- aim for 0 W at the main meter.
        zero_export = (
            inputs.sell_override
            and inputs.main_meter_power is not None
            and soc < _FULL_SOC
        )
        feedback = (
            (soc <= limit or house_power <= pv_power) and not starting and not zero_export
        )
        pv_out = max(0.0, pv_power - _block_margin(st, inputs, feedback))
        if soc <= limit:
            # At or below the minimum SoC: PV out only, the battery idles.
            target, status = pv_out, STATUS_BLOCKING_CHARGE_AT_LIMIT
        else:
            # PV covers the house, the surplus is exported; a house above
            # PV is covered by the battery as usual.
            target, status = max(house_power, pv_out), STATUS_BLOCKING_CHARGE
        if zero_export:
            target = _zero_export_target(st, inputs, target, starting)
            status = STATUS_BLOCKING_CHARGE_ZERO_EXPORT
        publish = _start_power if starting else _publish_power
        return BatteryHoldResult(st, None, status, True, publish(st, target, inputs))
    if st.blocking:
        st.blocking = False
        st.power_w = 0.0

    # How long has the battery been discharging in a row?
    discharging = inputs.battery_power > _DISCHARGE_W
    if discharging:
        if not st.discharge_start:
            st.discharge_start = now
    else:
        st.discharge_start = 0.0
        if st.waiting and soc < limit:
            # The wait ended without a hold (e.g. the cloud passed) --
            # don't hold for the dip it left behind (issue #14, rule 5).
            st.held_off_below = True
        st.waiting = False
    if soc >= limit:
        st.held_off_below = False
    discharge_seconds = now - st.discharge_start if st.discharge_start else 0.0
    wait_seconds = (
        _DISCHARGE_SECONDS_UNSTABLE
        if inputs.pv_big_shifts >= _UNSTABLE_PV_SHIFTS
        else _DISCHARGE_SECONDS
    )

    # Paused while battery_command belongs to someone else. Forgets its
    # state, so it starts cleanly afterwards (Node-RED: tvangslad).
    paused_status = None
    if inputs.battery_mode_manual:
        paused_status = STATUS_PAUSED_MANUAL
    elif inputs.battery_command not in (_COMMAND_INTERNAL, COMMAND_HOLD):
        paused_status = STATUS_PAUSED_OTHER_COMMAND
    if paused_status is not None:
        st.power_w = 0.0
        st.tenants_covering = False
        st.tenants_end_start = 0.0
        st.last_switch = 0.0  # May hold at once when the other command ends.
        st.discharge_start = 0.0
        st.waiting = False
        st.held_off_below = False
        if inputs.battery_mode_manual and inputs.battery_command == COMMAND_HOLD:
            # Manual means the inverter's own control plus the user's
            # buttons -- release our own hold rather than freeze it at
            # 0 W, which would block discharging until auto is back.
            st.holding = False
            return BatteryHoldResult(st, _COMMAND_INTERNAL, paused_status, False, None)
        st.holding = inputs.battery_command == COMMAND_HOLD
        return BatteryHoldResult(
            st, None, paused_status, inputs.battery_command == COMMAND_HOLD, None
        )

    active = inputs.battery_command == COMMAND_HOLD
    # Set by someone else (e.g. by hand): its target at once, like our own start.
    started_by_other = active and not st.holding
    if not active:
        st.power_w = 0.0

    # Should the hold be active? Only once SoC has reached the limit --
    # release again when PV has charged it a bit above.
    switch_ok = now - st.last_switch >= _MIN_SWITCH_SECONDS
    should_hold = active
    status = None
    # Issue #33: a car charging above the limit -- hold, so the battery
    # never covers the car (_car_target()). At or below the limit
    # the normal rules apply. Starting and stopping keep the minimum switch
    # time: they are the hold's only EEPROM writes.
    # Issue #33 (Claus 2026-11-10): only once the battery has covered the
    # car for _CAR_DISCHARGE_SECONDS (an active hold keeps covering) --
    # behind the charge curve at once, so the surplus charges the battery.
    car_cover = (
        inputs.car_charging
        and soc > limit
        and (
            active
            or inputs.behind_charge_curve
            or discharge_seconds >= _CAR_DISCHARGE_SECONDS
        )
    )
    # ... and lets go again while PV covers the house and the car with
    # room to spare -- the surplus then charges the battery.
    car_surplus = (
        car_cover
        and active
        and not inputs.behind_charge_curve
        and max(0.0, pv_power - _block_margin(st, inputs, False)) - house_power
        >= _CAR_RELEASE_SURPLUS_W
    )
    if not car_surplus:
        st.car_surplus_start = 0.0
    elif not st.car_surplus_start:
        st.car_surplus_start = now

    # Issue #187: the tenants behind the main meter, above the house's
    # floor. A car outranks them (the battery never covers a car).
    tenants_cover, tenants_paused = _tenants_wanted(st, inputs, soc, limit, active)
    tenants_ending = (st.tenants_covering or bool(st.tenants_end_start)) and not tenants_cover
    # Issue #227: set again below only while the hold waits.
    tenants_end_start, st.tenants_end_start = st.tenants_end_start or now, 0.0

    if car_cover:
        if car_surplus and now - st.car_surplus_start >= _CAR_RELEASE_SECONDS:
            if switch_ok:
                should_hold = False
                status = STATUS_CAR_CHARGING_ON_SURPLUS
            else:
                status = STATUS_WAITING_MIN_SWITCH_TIME
        elif active:
            should_hold = True
        elif switch_ok:
            should_hold = True
        else:
            status = STATUS_WAITING_MIN_SWITCH_TIME
    elif tenants_cover:
        if active or switch_ok:
            should_hold = True
        else:
            status = STATUS_WAITING_MIN_SWITCH_TIME
    elif tenants_ending and active and soc > limit:
        # Paused at the house's floor or the tenants are quiet: back to the
        # inverter's own control, which covers the house only. At or below
        # the limit the hold simply goes on holding (no EEPROM write).
        if (
            not inputs.tenants_cover or inputs.tenants_spare
        ) and now - tenants_end_start < _TENANTS_END_WAIT_SECONDS:
            # Issue #227: the hold covers the house alone meanwhile. Issue
            # #232: also when the house's floor stops the cover at 21:00.
            st.tenants_end_start = tenants_end_start
        elif switch_ok:
            should_hold = False
        else:
            status = STATUS_WAITING_MIN_SWITCH_TIME
    elif limit <= _FLOOR_LIMIT or (
        inputs.winter
        and limit < inputs.winter_limit
        and not inputs.grid_energy
        and not (inputs.car_locked and soc <= limit)
    ):
        # No (relevant) limit: always normal operation, at once.
        should_hold = False
        status = (
            STATUS_RELEASED_WINTER
            if inputs.winter and limit > _FLOOR_LIMIT
            else STATUS_RELEASED_NO_LIMIT
        )
    elif not active and soc <= limit:
        if soc == limit and discharging:
            st.waiting = True
        if soc <= limit - _WAIT_MAX_POINTS_BELOW:
            # Far below: hold at once, waiting or not.
            hold_now = True
        elif soc == limit or st.waiting:
            # At the limit, or dipped below it during the wait: hold only
            # once the battery has kept discharging long enough --
            # otherwise the inverter manages by itself (issue #14: longer
            # on a cloudy day, and a dip during the wait doesn't count).
            hold_now = discharge_seconds >= wait_seconds
            if not hold_now:
                if soc < limit:
                    status = STATUS_WAITING_BELOW_LIMIT
                else:
                    status = STATUS_WAITING_DISCHARGE if discharging else STATUS_AT_LIMIT
        elif st.held_off_below and not discharging:
            # A wait ended below the limit without discharging since:
            # the inverter charges by itself (issue #14, rule 5).
            hold_now = False
            status = STATUS_BELOW_LIMIT_NOT_DISCHARGING
        else:
            # Below the limit: hold at once (all PV into the battery to
            # catch up).
            hold_now = True
        if hold_now:
            if switch_ok:
                should_hold = True
            else:
                status = STATUS_WAITING_MIN_SWITCH_TIME
    elif active and soc >= _release_soc(limit):
        if switch_ok:
            should_hold = False
        else:
            status = STATUS_WAITING_MIN_SWITCH_TIME

    st.tenants_covering = tenants_cover and should_hold
    if should_hold and not active:
        st.waiting = False
        st.held_off_below = False
        st.holding = True
        st.last_switch = now
        if car_cover:
            target, _ = _car_target(st, inputs, starting=True)
        elif tenants_cover:
            target = _tenants_target(st, inputs, starting=True)
        else:
            target, hold_status = _hold_target(soc, limit, pv_power, house_power, st.standby_w, st.from_above)
            if hold_status in _STANDBY_STATUSES:
                target = _standby_import(st, inputs, learn=False)
            elif hold_status == STATUS_HOLDING_AT_LIMIT:
                target = _limit_loop_target(st, inputs, target, soc > limit, in_loop=False)
                st.limit_loop = True
        return BatteryHoldResult(
            st, COMMAND_HOLD, STATUS_HOLD_STARTED, True, _start_power(st, target, inputs)
        )
    if not should_hold and active:
        st.car_surplus_start = 0.0
        st.holding = False
        st.power_w = 0.0
        st.last_write = now
        st.last_switch = now
        return BatteryHoldResult(
            st,
            _COMMAND_INTERNAL,
            status or (STATUS_TENANTS_PAUSED_HOUSE_RESERVE if tenants_paused else STATUS_RELEASED),
            False,
            None,
        )

    st.holding = active
    if not active:
        if status is None and inputs.car_charging and soc > limit:
            status = STATUS_CAR_CHARGING_ON_SURPLUS
        if status is None and tenants_paused:
            status = STATUS_TENANTS_PAUSED_HOUSE_RESERVE
        return BatteryHoldResult(st, None, status or STATUS_NORMAL_OPERATION, active, None)

    # The power while the hold is active.
    fine = False
    if car_cover:
        target, status = _car_target(st, inputs, starting=started_by_other)
    elif tenants_cover:
        target, status = _tenants_target(st, inputs, starting=started_by_other), STATUS_COVERING_TENANTS
    else:
        target, hold_status = _hold_target(soc, limit, pv_power, house_power, st.standby_w, st.from_above)
        if hold_status in _STANDBY_STATUSES:
            target = _standby_import(st, inputs, learn=not started_by_other)
            # Issue #189 (Claus 2026-12-15): whole steps, so half a step is
            # due -- the normal 2-step deadband up kept the start's 2-step
            # import (275 W rounded up) after the standby learned down to 1
            # step, and the battery charged ~200 W all morning.
            fine = True
        elif hold_status == STATUS_HOLDING_AT_LIMIT:
            target = _limit_loop_target(
                st, inputs, target, soc > limit, in_loop=in_limit_loop and not started_by_other
            )
            st.limit_loop = True
        if soc > limit:
            status = status or hold_status
        else:
            status = hold_status
    if started_by_other:
        power = _start_power(st, target, inputs)
    else:
        power = _publish_power(st, target, inputs, fine=st.limit_loop or fine)
    return BatteryHoldResult(st, None, status, active, power)


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


@dataclass
class PwMngtBatteryHoldStoredData(ExtraStoredData):
    """BatteryHoldState across restarts (Node-RED keeps its context in a
    file for the same reason: the minimum switch time and cooldown must
    survive a restart)."""

    state: BatteryHoldState

    def as_dict(self) -> dict[str, Any]:
        return vars(self.state).copy()

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> "PwMngtBatteryHoldStoredData":
        power_w = restored.get("power_w", 0.0)
        return cls(
            BatteryHoldState(
                holding=bool(restored.get("holding", False)),
                power_w=float(power_w) if power_w is not None else None,
                last_write=float(restored.get("last_write") or 0.0),
                last_switch=float(restored.get("last_switch") or 0.0),
                discharge_start=float(restored.get("discharge_start") or 0.0),
                waiting=bool(restored.get("waiting", False)),
                held_off_below=bool(restored.get("held_off_below", False)),
                blocking=bool(restored.get("blocking", False)),
                block_correction=float(restored.get("block_correction") or 0.0),
                last_block_correction=float(restored.get("last_block_correction") or 0.0),
                standby_w=float(restored.get("standby_w") or _STANDBY_START_W),
                last_standby_learn=float(restored.get("last_standby_learn") or 0.0),
                car_surplus_start=float(restored.get("car_surplus_start") or 0.0),
                tenants_covering=bool(restored.get("tenants_covering", False)),
                tenants_high_start=float(restored.get("tenants_high_start") or 0.0),
                tenants_low_start=float(restored.get("tenants_low_start") or 0.0),
                tenants_end_start=float(restored.get("tenants_end_start") or 0.0),
                from_above=bool(restored.get("from_above", False)),
            )
        )


class PwMngtBatteryHoldSensor(RestoreEntity, SensorEntity):
    """Battery hold power -- runs calculate_battery_hold() and writes
    battery_command. See the module docstring."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    # Changes with every PV update -- not worth a row in the Recorder each time.
    _unrecorded_attributes = frozenset({"target_power"})

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry, hass: HomeAssistant) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = 0.0
        self._attr_extra_state_attributes = {}
        self._entry = entry
        self._state = BatteryHoldState()

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._soc_entity_id = entity_map.get(ENTITY_KEY_BATTERY_SOC) or None
        self._main_meter_entity_id = entity_map.get(ENTITY_KEY_MAIN_METER_POWER) or None
        self._house_entity_id = find_entity_by_name(
            hass, GROWATT_MODBUS_PLATFORM, GROWATT_MODBUS_HOUSE_CONSUMPTION
        )
        self._house_readings: deque[float] = deque(maxlen=_HOUSE_MEDIAN_READINGS)
        # Issue #213: what the tenants' cover goes by.
        self._house_average = TimeAverage(_TENANTS_AVERAGE_SECONDS)
        self._main_meter_average = TimeAverage(_TENANTS_AVERAGE_SECONDS)
        self._tenants_average = TimeAverage(_TENANTS_AVERAGE_SECONDS)

    @property
    def extra_restore_state_data(self) -> PwMngtBatteryHoldStoredData:
        return PwMngtBatteryHoldStoredData(self._state)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        restored = await self.async_get_last_extra_data()
        if restored is not None:
            self._state = PwMngtBatteryHoldStoredData.from_dict(restored.as_dict()).state

        self.async_on_remove(
            event.async_track_time_interval(
                self.hass, self._handle_trigger, timedelta(seconds=_RUN_INTERVAL_SECONDS)
            )
        )
        trigger_entity_ids = [
            entity_id
            for entity_id in (
                pv_properties.pv_total_entity_id(self.hass, self._entry),
                pv_properties.battery_data_entity_id(self.hass, self._entry),
                pv_properties.battery_command_entity_id(self.hass, self._entry),
                pv_properties.battery_mode_entity_id(self.hass, self._entry),
            )
            if entity_id
        ]
        if trigger_entity_ids:
            self.async_on_remove(
                event.async_track_state_change_event(self.hass, trigger_entity_ids, self._handle_trigger)
            )
        # Issue #33: follow the car's charging power.
        self.async_on_remove(
            charger_properties.async_track_car_charging(self.hass, self._entry, self._handle_trigger)
        )
        # Issue #200: a car starts or stops charging from the battery.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_car_battery(self._entry.entry_id), self._handle_trigger
            )
        )
        # Issue #42: collect House Consumption readings for the median --
        # no run of its own, the hold keeps its own triggers.
        if self._house_entity_id:
            self._add_house_reading()
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass, [self._house_entity_id], self._handle_house_changed
                )
            )
        # Issue #213: collect the main meter's and the tenants' readings for
        # their averages -- no run of its own either.
        if self._main_meter_entity_id:
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass, [self._main_meter_entity_id], self._handle_main_meter_changed
                )
            )
        self._run()

    @callback
    def _handle_main_meter_changed(self, _event) -> None:
        self._add_tenants_readings()

    def _add_tenants_readings(self) -> None:
        """Tenants power follows the main meter, so both are read here."""
        now = dt_util.utcnow().timestamp()
        self._main_meter_average.add(now, self._read_main_meter_power())
        self._tenants_average.add(
            now, self._read(pv_properties.tenants_power_entity_id(self.hass, self._entry))
        )

    @callback
    def _handle_house_changed(self, _event) -> None:
        self._add_house_reading()

    def _add_house_reading(self) -> None:
        value = self._read(self._house_entity_id)
        if value is not None:
            self._house_readings.append(value)
            self._house_average.add(dt_util.utcnow().timestamp(), value)

    def _house_power(self) -> float | None:
        """Issue #42: the median of the last House Consumption readings,
        or None while there is none."""
        return statistics.median(self._house_readings) if self._house_readings else None

    @callback
    def _handle_trigger(self, _event_or_now=None) -> None:
        self._run()

    @callback
    def _run(self) -> None:
        inputs = self._read_inputs()
        result = calculate_battery_hold(self._state, inputs)
        self._state = result.state

        native_value = result.state.power_w if result.active else 0.0
        attributes = {
            "active": result.active,
            "status": result.status,
            "target_power": result.target_power_w,
            # Issue #73: the winter limit in use (None outside winter).
            "winter_limit": inputs.winter_limit if inputs.winter else None,
            # Issue #232: the SoC kept for the house alone (None: the
            # tenants aren't covered in this hour).
            "tenants_floor": inputs.tenants_floor,
        }
        if native_value != self._attr_native_value or attributes != self._attr_extra_state_attributes:
            self._attr_native_value = native_value
            self._attr_extra_state_attributes = attributes
            self.async_write_ha_state()

        # Last: the select's state change re-triggers this sensor at once.
        if result.command is not None:
            async_dispatcher_send(
                self.hass, signal_set_battery_command(self._entry.entry_id), result.command
            )

    def _read_inputs(self) -> BatteryHoldInputs:
        battery_power = pv_properties.battery_power_w(self.hass, self._entry)
        command_entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        command_state = self.hass.states.get(command_entity_id) if command_entity_id else None
        limit = self._read(pv_properties.battery_data_entity_id(self.hass, self._entry))
        return BatteryHoldInputs(
            limit=limit,
            soc=self._read(self._soc_entity_id),
            pv_power=self._read(pv_properties.pv_total_entity_id(self.hass, self._entry)),
            house_power=self._house_power(),
            battery_power=battery_power,
            battery_command=(
                command_state.state
                if command_state is not None and command_state.state not in ("unknown", "unavailable")
                else None
            ),
            battery_mode_manual=pv_properties.is_battery_mode_manual(self.hass, self._entry),
            now=dt_util.utcnow().timestamp(),
            winter=dt_util.now().month in _WINTER_MONTHS,
            grid_energy=self._read_grid_energy(),
            winter_limit=read_winter_min_limit(self.hass, self._entry),
            pv_big_shifts=self._read_pv_big_shifts(),
            step_w=self._read_step_w(),
            sell_override=pv_properties.sell_override_on(self.hass, self._entry),
            main_meter_power=self._read_main_meter_power(),
            **self._read_tenants(limit),
            **self._read_car_charging(),
        )

    def _read_tenants(self, limit: float | None) -> dict[str, Any]:
        """Issue #187: the tenants' inputs -- nothing while the switch is
        off, or outside the hours tenants_allowed() and (issue #232)
        _spare_floor() give them."""
        if limit is None or not pv_properties.tenants_cover_on(self.hass, self._entry):
            return {}
        if granted(self._entry.entry_id) is not None:
            # Issue #200: down to the stop SoC the battery is the car's.
            return {}
        now = dt_util.now()
        day = self._tenants_day(now)
        spare = not tenants_allowed(
            now.hour, day, pv_properties.sell_override_on(self.hass, self._entry)
        )
        if spare and _TENANTS_SPARE_UNTIL <= now.hour < _TENANTS_SPARE_FROM:
            return {}
        house_hourly = self._house_hourly_kwh()
        if house_hourly is None:
            return {}
        if spare:
            floor = self._spare_floor(now, house_hourly)
            if floor is None:
                return {}
            floor = max(limit, floor)
        else:
            floor = tenants_house_floor(
                limit,
                now.hour,
                now.minute,
                house_hourly,
                day.covered_hours if day is not None else list(_TENANTS_DEFAULT_COVERED_HOURS),
                self._next_charge_hour(now.hour),
                pv_properties.battery_min_soc(self.hass, self._entry),
                self._battery_size(),
                pv_properties.battery_factor(self.hass, self._entry),
            )
        # The latest readings too, so a sensor that has gone unavailable
        # stops the cover.
        self._add_tenants_readings()
        timestamp = now.timestamp()
        return {
            "tenants_cover": True,
            "tenants_power": self._tenants_average.average(timestamp),
            "tenants_floor": floor,
            "tenants_spare": spare,
            "main_meter_average": self._main_meter_average.average(timestamp),
            "house_average": self._house_average.average(timestamp),
        }

    def _battery_size(self) -> float:
        return self._read(pv_properties.battery_size_entity_id(self.hass, self._entry)) or 0.0

    def _spare_floor(self, now, house_hourly: dict[int, float]) -> float | None:
        """Issue #232: tenants_spare_floor() from tonight's plan -- None
        while there is no planned grid charge ahead."""
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        # Until midnight only a plan for tomorrow is tonight's: "yes_today"
        # still has last night's hours.
        planned = "yes_tomorrow" if now.hour >= _TENANTS_SPARE_FROM else "yes_today"
        if state is None or state.state != planned:
            return None
        try:
            charge_target = float(state.attributes.get("charge_target"))
        except (TypeError, ValueError):
            return None
        battery_size = self._battery_size()
        if battery_size <= 0:
            return None
        charge_hours = self._charge_hours_ahead(now.hour)
        # What the cars leave of the fuse (issue #198), as the plan counts
        # it. Those shares are the night's: today's own evening hours are whole.
        night = now.date() + timedelta(days=1 if now.hour >= _TENANTS_SPARE_FROM else 0)
        shares = get_budget(self._entry.entry_id).car_shares(night.isoformat())
        whole_hours = sum(
            share_of(shares, hour) if hour < _TENANTS_SPARE_UNTIL else 1.0 for hour in charge_hours
        )
        max_charge = effective_max_charge(
            self._read(pv_properties.battery_max_charge_effect_entity_id(self.hass, self._entry))
        )
        return tenants_spare_floor(
            now.hour,
            now.minute,
            house_hourly,
            charge_hours,
            charge_room_pct(whole_hours, battery_size, max_charge),
            charge_target,
            pv_properties.battery_min_soc(self.hass, self._entry),
            battery_size,
            pv_properties.battery_factor(self.hass, self._entry),
            self._read(self._soc_entity_id),
        )

    def _house_hourly_kwh(self) -> dict[int, float] | None:
        """Issue #187: the house's own kWh for each hour 17-06 from
        consumption_data's averages (without the chargers when known) --
        None while they are missing: then the tenants aren't covered at
        all, rather than without a reserve for the house."""
        entity_id = pv_properties.consumption_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None

        def average(*keys: str) -> float | None:
            for key in keys:
                try:
                    value = state.attributes.get(key)
                    if value is not None:
                        return max(float(value), 0.0)
                except (TypeError, ValueError):
                    continue
            return None

        evening = average("evening_average_adjusted", "evening_average")
        late = average("late_evening_average_adjusted", "late_evening_average")
        night = average("nighttime_average_adjusted", "nighttime_average")
        if evening is None or late is None or night is None:
            return None
        hourly = {hour: evening / 4 for hour in range(17, 21)}
        hourly.update({hour: late / 3 for hour in range(21, 24)})
        hourly.update({hour: max(night - evening - late, 0.0) / 6 for hour in range(0, 6)})
        return hourly

    def _tenants_day(self, now) -> TenantsDay | None:
        """Issue #187: today's grid charged plan from Battery charge
        status, or None when last night didn't charge from the grid."""
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.attributes.get("today_covered_date") != now.date().isoformat():
            return None

        def hours(key: str) -> list[int]:
            value = state.attributes.get(key)
            try:
                return [int(h) for h in value] if isinstance(value, list) else []
            except (TypeError, ValueError):
                return []

        return TenantsDay(hours("today_covered_hours"), hours("today_day_hours"))

    def _next_charge_hour(self, hour: int) -> int | None:
        """Issue #187: the next planned grid charge hour before 06:00."""
        return next(iter(self._charge_hours_ahead(hour)), None)

    def _charge_hours_ahead(self, hour: int) -> list[int]:
        """The planned grid charge hours after this one and before 06:00, in
        time order -- today's evening hours (today_charge_hours) and
        tonight's (hour_N)."""
        entity_id = pv_properties.battery_charge_status_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return []
        today = set(state.attributes.get("today_charge_hours") or [])
        hours: list[int] = []
        current = (hour + 1) % 24
        while current != 6:
            if (current >= 17 and current in today) or (
                current < 6 and state.attributes.get(f"hour_{current}") is True
            ):
                hours.append(current)
            current = (current + 1) % 24
        return hours

    def _read_main_meter_power(self) -> float | None:
        """Issue #171: Main meter power (W, positive = buying), or None."""
        value = self._read(self._main_meter_entity_id)
        if value is None:
            return None
        return value * pv_properties.power_sign(self._entry, ENTITY_KEY_MAIN_METER_POWER)

    def _read_step_w(self) -> float:
        """Issue #54: 1 % of the inverter's max AC output in W -- Node-RED's
        150 W while it is 0 or can't be read."""
        max_kw = self._read(pv_properties.inverter_max_ac_kw_entity_id(self.hass, self._entry))
        return max_kw * 10.0 if max_kw and max_kw > 0 else _DEFAULT_STEP_W

    def _read_car_charging(self) -> dict[str, Any]:
        """Issue #33: car_charging/car_power_w/behind_charge_curve for
        BatteryHoldInputs. Issue #200: without the car the battery may
        charge -- that one counts as the house's."""
        grant = granted(self._entry.entry_id)
        car = charger_properties.car_charging(
            self.hass, self._entry, skip_charger=grant.charger_id if grant is not None else None
        )
        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if grant is not None:
            return {"car_charging": car.charging, "car_power_w": car.power_w}
        return {
            "car_locked": bool(state and state.attributes.get("car_lock") is not None),
            "car_charging": car.charging,
            "car_power_w": car.power_w,
            "behind_charge_curve": bool(state and state.attributes.get("behind_charge_curve")),
        }

    def _read_grid_energy(self) -> bool:
        """Issue #60: whether battery_data's ledger holds grid-bought
        energy (soc_grid > 0). False while it isn't there."""
        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        try:
            return bool(state and float(state.attributes.get("soc_grid") or 0) > 0)
        except (TypeError, ValueError):
            return False

    def _read_pv_big_shifts(self) -> int:
        """The PV big shifts last 60 min sensor -- 0 (the normal wait)
        while it isn't there or is unknown."""
        shifts = self._read(pv_properties.pv_big_shifts_entity_id(self.hass, self._entry))
        return int(shifts) if shifts is not None else 0

    def _read(self, entity_id: str | None) -> float | None:
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None
