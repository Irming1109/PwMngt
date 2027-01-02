"""Battery charge decision: the PV device's battery_charge_status sensor
-- whether the battery should be charged from the grid tonight, based on
tomorrow's spot price spread.

Port of Claus's Node-RED function "Skal batteri lades" (tab "Batteri
styring NY"), which writes sensor.pv_battery_charge. data/battery_data.py
already reads this sensor's state (only "yes_today" matters there) and
its avg_cheapest_hours attribute.

select.battery_mode (select.py, Old: select.pv_battery_mode -- declared
in Node-RED but never actually read anywhere there) gates _run() too:
while it's "manual", _run() does nothing at all (Claus, 2026-10-14) --
see data/battery_charge_level.py's own docstring for the matching gate
on the actuation side. _handle_midnight() and the postpone button are
NOT gated by it -- see _handle_midnight()'s own docstring.
DIFF (issue #52, Claus 2026-11-07): switching to "manual" clears the
status to "not_calculated" (and stops a running automatic grid charge,
same as postponing, issue #18), so the sensor never shows a plan nothing
will carry out. Switching back to "auto" decides again right away (same
as cancelling a postponement, issue #44) instead of acting on a plan
made before the switch.

Hourly nudge (Claus, 2026-10-14: "min node red forsøgte at beregne hver
hele klokketime" -- traced from the flow export, not guessed): on the
*same* tab as "Skal batteri lades" itself, Node-RED has its own inject
"Time" (cron "0 0-23 * * *", every hour on the hour) -> a fixed 30 s
delay -> read battery_charge_status ("Status") -> switch (only if it's
"not_calculated" or "yes_today") -> time-range-switch 539e00bafbeb80df
(14:00-23:30) -> a further fixed 5 s delay -> straight back into "Skal
batteri lades". So a stuck "not_calculated" (or an already-decided
"yes_today" worth re-validating as the evening's prices/surplus data
firms up) gets re-tried every hour through the afternoon/evening,
instead of only on the evening-window triggers below or at midnight.
This is a separate chain from data/battery_charge_level.py's own hourly
trigger (different tab, different purpose -- that one re-runs "Bestem
ladeeffekt", not "Skal batteri lades"), even though both happen to use
the same Node-RED cron pattern and a fixed 30 s first delay.

Partial night charge (issue #43, Claus 2026-11-05 -- new, not in
Node-RED): Node-RED charges all the way to target or not at all ("Nej
(overskud)" when tomorrow's 08-16 forecast minus the day consumption
covers the battery). Here tomorrow's forecast is taken cautiously --
0.7 x Solcast's normal estimate (_CAUTIOUS_PV_FACTOR) -- and only what that
expected surplus leaves short is charged: charge_target, the shortfall
in % of the battery (rounded up, at least the battery's minimum SoC, at
most target). PV fills the rest up to target during the day. The same
cautious surplus decides "no_surplus", so a day that only just covered
the battery with the normal forecast now gets a small charge ("rather a
little too much than too little"). data/battery_charge_level.py stops the
charge and plans the night (#22) on charge_target.
DIFF (issue #107, Claus 2026-11-28): the cautious forecast was the
middle between Solcast's normal and pessimistic (estimate10) estimate.
Logged on four installations (61 days, 11-27 Nov 2026), estimate10 pulled
the wrong way: on days with a very low estimate10 the sun delivered 126 %
of normal on average, so the night charge took too much grid energy on
sunny days. 0.7 x normal beat the middle on both sides (kWh charged too
little 23.4 vs 32.0, too much 50.1 vs 52.6, MAE 1.20 vs 1.39 kWh of
surplus) and, like Node-RED, uses the normal estimate only.

Value-based night charge (issue #50, Claus 2026-11-07 -- new, not in
Node-RED): Node-RED compares the cheapest charge hours with the 5 most
expensive evening hours 17-23 and then charges for the whole night
17-06. The expensive hours (typically 17-21) paid for the rest, but the
energy for 21-06 was charged at about the price it saves, plus ~15 %
loss. Now the grid charge only covers the evening hours worth it: the
hours 17-23 tomorrow whose price is at least the break-even price -- the
average charge price + the price difference (select
pv_battery_price_difference, compared with the average of the 5 most
expensive evening hours in Node-RED). The loss is left out on purpose
(Claus, 2026-11-07): the user should be able to see from the prices
alone why an hour counts -- the price difference is the margin for it. The night hours 00-06 never count: their
prices aren't known when the decision is made, and they're usually close
to the charge price. The expected consumption in those hours (net of
tomorrow's PV 17-21) x the nightly target's margin becomes the grid
charge's target, before #43 takes the PV surplus off. No hour worth it
-> "no_price"; a cautious PV surplus covering those hours ->
"no_surplus". Once one hour is worth it, the charge always covers 17-21
too (Claus, 2026-11-07): the battery is free from 17 (data/battery_data.py
-- Node-RED's FRI_17_21_UANSET_PRIS), so a charge that leaves 17-21 short
would be spent there anyway, before the later hour it was meant for. The break-even price uses the charge hours the full
target would need -- more hours, a higher average, so on the safe side.
Battery nightly target keeps covering the whole night: it decides how
much PV the battery keeps (data/battery_data.py's charge curve), and PV
kept for the night saves the full purchase price against selling it at
the spot price.

Daytime hours (issue #59, Claus 2026-11-09 -- new, not in Node-RED):
tomorrow's hours 06-16 whose price is at least the same break-even price
count too. The charge adds what the house is expected to use in them
(consumption_data's hourly average without the chargers, minus Solcast's
normal hourly forecast -- not the cautious one: a battery filled from the
grid on a sunny day would sell its PV cheaply) on top of the evening
hours, and those hours alone are worth a charge too (it then still covers
17-21). The evening part is the floor: data/battery_data.py lets the
battery discharge in those daytime hours, but only down to day_floor_soc,
so the evening keeps what was planned for it. Issue #70 (Claus
2026-11-12): day_floor_soc is evening_reserve_soc minus the part #43 took
off the charge for tomorrow's PV surplus -- the PV refills it before the
evening. With the full reserve as the floor, a charge cut by the surplus
left the battery nothing to cover the daytime hours with (Kasper
2026-11-12: charged to 33 %, floor 32 %, 1 of 8 % covered in 07-08).
Issue #163 (Claus 2026-12-02): that floor is per hour (day_floors) -- the
part of the PV refill still to come after the hour, so the hours after the
sun keep the whole evening reserve -- and the PV only refills what fits
above the final target. A sale never charges the room tomorrow's PV
surplus fills from the grid (issue #174: the PV the battery keeps).
Issue #104 (Claus 2026-11-19): the battery only holds _DAY_CHARGE_CEILING
less the evening reserve for the daytime hours. When they need more, only
the dearest of them that fit are planned (whole hours first; the room left
goes to the dearest hour after them, since the battery discharges in time
order and stops at the floor) -- otherwise the battery ran empty in the
morning and the card promised more kWh than it holds (10 kWh battery,
reserve 49 %: 10.4 kWh promised, about 4.3 kWh room).
Issue #181 (Claus 2026-12-07): the evening no longer takes its share
first. When the daytime and evening hours together need more than the
battery holds up to the ceiling, fit_battery_hours() splits the room
between day and evening where it saves the most, whatever the time of day.
The evening is weighed as a whole, in time order (it is free from 17:00,
so the battery covers it from 17 on), so a cheap 17 doesn't keep the
battery from dearer hours after it. A daytime hour that doesn't fit whole
takes what is left when no chosen daytime hour comes after it. The evening
reserve is then only what the
chosen evening hours need. On 2026-12-07 07-09 cost 6.1-7.2 kr and 17-20
3.5-4.2 kr: Torsten's 11 kWh battery was charged to 100 %, held there
06-08 (#155) and at 80 % 10-16 for the evening, while the house bought from
the grid. A normal day -- the evening dearest, or everything fits -- gives
the same plan as before. #155's hold above the ceiling needs no change:
it only holds the battery in hours the split left out.

Day end at 16:55 (issue #2, Node-RED: inject "16:55" on the same tab):
a "yes_today" still standing then goes back to "not_calculated" and a
running grid charge is stopped -- see _handle_day_end().

DIFF (issue #223, Claus 2026-12-26): a "yes_today" with charge hours left
before 17:00 is never replaced by tomorrow's plan, whatever triggers it
(day_hours_left()). Node-RED's hourly nudge does replace it from 14:00:
on 2026-12-26 the charge planned for 14-16 was gone at 14:00:35. The night
is planned when the target is reached, or at the first hourly nudge after
the last charge hour -- once the charge itself has stopped.

Deliberate differences from Node-RED (each marked "DIFF" below):
- The "Udskyd ladning" (postpone) button (button.py's
  postpone_battery_charge, Old: button.pv_battery_udskyd) ported as a
  genuine toggle, same as Node-RED's own "Udskudt ?" api-current-state
  node (Claus, 2026-10-14: "den skal virke som den gør i node-red ...
  den skal toggle"): already deferred ("no_deferred") -> back to
  "not_calculated"; anything else -> "no_deferred". Both directions
  clear all attributes (Node-RED's own "Udskyd"/"Ikke beregnet"
  ha-sensor nodes here both list no attributes at all). It also resets
  back to "not_calculated" at local midnight if still deferred -- new
  behaviour, not part of Node-RED's own Midnat chain; see
  _handle_midnight() for the two transitions that ARE Node-RED's own
  ("Ja (i morgen)" -> "Ja (i dag)", "Nej (pris)"/"Nej (overskud)" ->
  "Ikke beregnet"). Cancelling a deferral (pressing the button again)
  decides again right away, outside the evening window too -- Node-RED's
  "Udskydning annulleres" trigger (issue #44).
- The *check* for a deferred status, inside "Skal batteri lades" itself,
  is fixed rather than ported literally (Claus, 2026-10-14): Node-RED
  compares `initial_state === "Udskudt"` -- the bare word -- against the
  sensor's own previous state, but every place that actually *sets* the
  status writes "Nej (udskudt)" instead, so in Node-RED that comparison
  can never match and a deferral is silently overwritten on the very next
  recompute. Here it compares against "no_deferred" (this module's own
  name for "Nej (udskudt)") instead, so a deferral actually survives a
  recompute -- same priority as Node-RED intended (checked right after
  the fixed-price billing method, before the surplus/price-difference
  checks).
- The trigger that gates recomputation on "is tomorrow's PV forecast in
  yet" (Node-RED node "Prognose for imorgen") has a typo in Claus's own
  flow: its second constraint names entity_id "select.pv_battery_charge",
  which doesn't exist anywhere -- the values it's compared against
  ("Ikke beregnet, Nej (pris), Udskudt") are battery_charge_status
  values, so this is read as meaning sensor.pv_battery_charge (this
  sensor's own previous state), confirmed with Claus 2026-10-14. Ported
  as intended: don't recompute while forecast production tomorrow < 1, or
  while the current status is already "not_calculated"/"no_price"/
  "no_deferred". sensor.forventet_produktion_i_morgen is
  ENTITY_KEY_PV_FORECAST_TOMORROW (confirmed the same entity, Claus
  2026-10-14).
- battery_target (battery_nightly_target) is treated as "not ready yet"
  (skip the run, see _read_target()) rather than Node-RED's own `|| 0`
  fallback, which Claus hit in practice: right after a restart, a run
  before solar_data had computed anything read target as 0 and
  incorrectly locked in "no_charge_needed" (0% of any battery needs 0
  charge time).
- NEW (issue #64, Claus 2026-11-09, no Node-RED counterpart): with
  select.<pv>_pv_battery_sell_price_difference above 0, tonight's charge
  also fills the room left above the house's own plan (up to 95 %) for
  selling in tomorrow's dear hours: an hour 06-22 counts when its sale
  price (Strømligning's sale price for surplus production, issue #72 --
  hub_properties.sale_prices_tomorrow()) minus the charge price
  (the purchase price of the extra charge hours, incl. everything, plus
  _SALE_CHARGE_LOSS) is at least that threshold. The best hours first, each
  at most the battery's max power for an hour minus what the house takes
  of it, and only after the last charge hour. Issue #182 (Claus
  2026-12-07): that is checked for each number of extra charge hours, with
  the hours #75/#159 move to today counted as before the sale -- a bigger
  sale needing a daytime charge hour no longer drops the smaller one the
  night charges for in time. Issue #163 (Claus
  2026-12-02): the room tomorrow's cautious PV surplus fills is never
  charged for the sale, and the PV beyond the house's own plan (after
  the evening hours the charge does not cover) is sold too
  (pv_for_sale()), its cost being the sale price of the hours it comes in
  -- in the dearest hours, but an hour only sells PV that is in the
  battery by then; the PV is only sold along with a sale charged from the
  grid (a PV-only sale is issue #65). Issue #175 (Claus 2026-12-03): an
  hour selling under _SALE_MIN_HOUR_KWH is left out (the rest planned
  again), and a sale earning under _SALE_MIN_PROFIT in all isn't planned
  -- it isn't worth its commands. sale_hours/sale_floors (the SoC each sale
  hour stops at -- what the house still needs after it) are carried into
  "yes_today" for data/battery_data.py, which runs the sale.
- NEW (issue #183, Claus 2026-12-08, no Node-RED counterpart): today's
  sale was priced against last night's charge. Every plan made once
  tomorrow's prices are out weighs today's sale hours that haven't started
  against keeping the energy (revise_today_sale()): what was charged for
  them is paid either way, and a kWh kept saves the night charge it
  replaces (night_charge_chunks(), dearest first). The cheapest sale hours
  first, a kWh is kept while its sale price minus that charge price /
  (1 - _SALE_CHARGE_LOSS) is below the sale threshold -- the plan's own
  sum, and a sale costs one cycle more than keeping. What the night charge
  doesn't need is sold as planned, and #175's minimums apply. The night is
  then planned again from the higher SoC, Battery data takes the revised
  hours/floors (today_sale_*), and sale_kept tells the battery card. On
  8 Dec the night cost ~1.88 kr against ~1.0 the night before, so the
  2.56/2.62 kr sale kept ~32 kWh.
- NEW (issue #186, Claus 2026-12-08): battery_factor is a calibration for
  the house's consumption and doesn't fit energy sold to the grid (Claus: a
  sale cost ~1.04 kWh of SoC per kWh sold, the plan counted 0.936). The
  sale's own kWh -- its room, extra charge (sale_target()), PV for sale,
  the sold part of sale_floors() and #183's revision -- use
  battery_sale_factor (measured in data/consumption_data.py, until then
  battery_factor); the charge power per hour and the house keep
  battery_factor.
- NEW (issue #75, Claus 2026-11-13): the plan is made as soon as
  tomorrow's real prices are out (~13:10, the "tomorrow" sensor turning
  "on") instead of waiting for the 14:00 hourly nudge, and a planned
  charge hour moves to one of today's remaining whole hours before 17:00
  when that hour is at least _MOVE_MIN_GAIN cheaper (dearest planned hour
  first, cheapest of today's first) -- a move, not a bigger charge.
  today_charge_hours/today_charge_date/moved_from_hours tell
  data/battery_charge_level.py to charge in today's hours while the
  status is still "yes_tomorrow". The energy isn't held through the
  evening: it becomes ordinary grid cells in data/battery_data.py (used
  17-21, price-protected 21-06), and what is left counts in the night's
  SoC, so the night charges less up to the target.
  Issue #166 (Claus 2026-12-03): while it charges, the grid covers the
  house too -- moving the hour moves the house's consumption in it to
  today's price, and the battery covers the planned hour's house instead
  (move_gain()). An hour only moves when the whole of it gains at least
  _MOVE_MIN_GAIN per kWh charged; 23:00 at 3.31 kr bought ~5 kWh for the
  house that the battery would have covered at ~2.94 kr.
- DIFF (issue #105, Claus 2026-11-20 -- no Node-RED counterpart): the
  user can pick the night's charge target on the battery card (actions
  pwmngt.set_night_charge_target / reset_night_charge_target). It holds
  for that one night only (manual_night = the date the night ends): the
  plan is made once with charge_target = the user's value (cheapest hours
  for it, no sale -- a sale would sell what the user chose to keep) and
  no trigger re-plans it while it stands. At or below the min SoC it
  means "no grid charge tonight" (status "no_manual"). auto_charge_target/
  auto_status show what the automation would have chosen; a snapshot of
  that plan (_auto_plan) is what "reset" goes back to once the night has
  started (before it, reset simply plans again). Changed during the night
  itself, the standing "yes_today" plan gets the new target and the
  cheapest of the night's remaining hours (today's prices). A manual
  target may always go to 100 %.
- DIFF (Claus 2026-11-20 -- no Node-RED counterpart): the night charge is
  planned to at most 95 % (_DAY_CHARGE_CEILING) -- or 100 % when
  tomorrow's PV forecast 08-16 is at most a fifth of the average daytime
  consumption 08-16, or at most _LOW_PV_TOLERANCE_KWH above that
  (night_charge_ceiling(), attribute charge_ceiling): on such a dark day
  the PV won't fill the last 5 % anyway.
- DIFF (Claus 2026-11-26 -- no Node-RED counterpart): a planned target at
  most 2 points below the ceiling (_ROUND_UP_TO_CEILING_POINTS) is planned
  to the ceiling itself (99 -> 100, 93 -> 95). Not for a manual target.
- NEW (issue #141, Claus 2026-11-28 -- no Node-RED counterpart): the
  night charge goes to 100 % less the room tomorrow's expected PV surplus
  (the cautious one, #43) fills -- full_charge_soc(), the same sum as
  partial_charge_target() -- when that is above the planned charge target
  and the cheapest charge hours for it cost at most
  select.<pv>_pv_battery_always_charge_price on average (kr/kWh, the same
  purchase price incl. everything as the rest of the plan; "0.00" = off)
  -- also when no hour tomorrow pays for the charge (no "no_price"/
  "no_surplus"/"no_charge_needed"). Nothing while the surplus is unknown.
  The sale (#64) is planned as usual, within that target. A manual target
  (#105) still wins. Attributes full_charge (bool), full_charge_soc and
  full_charge_price (that average). Issue #224 (Claus 2026-12-26): 98 and
  99 % are rounded up to 100 -- balancing (#218) needs a target of 100.
- DIFF (issue #166, Claus 2026-12-02): the charge hours are counted from
  the SoC expected at midnight -- the SoC now minus the house's average
  consumption for the rest of today, no PV counted (expected_start_soc(),
  attribute start_soc) -- plus _PLAN_RESERVE_HOURS, instead of from an
  empty battery; from empty while it is unknown. So fewer, cheaper hours
  are planned: the break-even price (#50), the sale's extra hours (#64)
  and the full charge (#141) are priced at the hours really charged, and
  the hours the battery doesn't need are left to the sale. An evening
  that uses more than its average is caught by battery_charge_level,
  which decides every hour from the SoC then (#22/#157/#166). Claus
  2026-12-02: 10 hours planned from empty, SoC 59 % at 16:42 needed about
  5. "no_charge_needed" stays Node-RED's (a target of 0).
  Claus 2026-12-03: a plan at 23:00 counted from 26 % (SoC 33 % minus the
  hour 23-24) put that very hour in as an 8th charge hour, though the
  battery doesn't cover the house while it charges -- and the plan at
  13:16 counted on 57 % at midnight, not on today's own sale 16-19, which
  left 33 %. So today's planned sale takes the SoC down to each sale
  hour's floor, and today's own charge hours are left out of the
  consumption: plan_with_today_charge() plans again with the charge hours
  the plan chose, until the hours it counted on are the ones it charges
  in (else the first plan, which counted on none). Claus 2026-12-07:
  night protection held the battery at 48 % from 21:00 while the plan
  counted on 26 % -- in the other hours the SoC never goes below
  battery_data's planned min SoC for the hour (its min_soc_plan).
- NEW (issue #174, Claus 2026-12-03 -- no Node-RED counterpart): the PV
  that fills the battery is worth at least its sale price in the hour it
  comes in, not nothing. Tomorrow's cautious PV surplus is shared out over
  the hours by the normal hourly forecast (direct_sale_pv()); the part in
  hours whose sale price is at least the charge price (the cheapest hours
  a charge to _SALE_CHARGE_CEILING needs) plus the sale threshold is sold
  straight to the grid -- only while selling is on (threshold above 0):
  with it off, the user wants no grid energy bought to sell, so the plan
  is as before #174. The battery keeps room only for the rest -- in #43's charge
  target, #141's full charge, #163's sale room and PV for sale and the
  daytime floors -- and the room the direct PV would have filled is
  charged from the grid up to _SALE_CHARGE_CEILING (pv_direct_fill), so the
  battery is full when that PV comes. On an ordinary day with cheap midday
  prices nothing changes. Rene 2026-12-03: charged to 52 % at 2.45 kr, the
  PV went into the battery instead of selling at 4.6-6.7 kr -- about 25 kr
  lost. The order of the hours is not counted on: dear PV before the cheap
  hours still goes into a battery with room.
- NEW (issue #214, Claus 2026-12-19 -- no Node-RED counterpart): the plan
  counted on exactly the average evening, so every evening above it ran
  short before 21:00 (3 of 7 evenings 12-18 December). The night charge now
  keeps one average evening hour more (evening_extra_soc(), attribute
  evening_extra_soc): a missing kWh costs the dear evening price less the
  charge price, while one left over is used after 21:00 or makes the next
  night's charge smaller. Only while the hours 21-23 cost more than the
  charge incl. its loss, and only in the room the plan leaves below the
  ceiling and battery_nightly_target. It is part of evening_reserve_soc, so the daytime hours and a
  sale before 21:00 don't use it. covered_kwh stays the expected use.
- NEW (issue #198, Claus 2026-12-24 -- no Node-RED counterpart): an hour a
  car is planned to charge in only counts with what the main fuse leaves
  the battery (battery_car_room.py, attribute charge_hour_shares), so more
  hours are planned, and one without room for "Charge 25" isn't. Every
  price average is weighted by what each hour charges. A car planned,
  changed or dropped after the plan was made re-plans it until midnight
  (_handle_car_hours_changed()) -- a target the user chose keeps its
  percent. Without a planned car every plan is as before.
- NEW (issue #243, Claus 2027-01-01 -- no Node-RED counterpart): a single
  daytime hour left out between two hours the plan covers is covered too
  when its price is at most _LONE_HOUR_MARGIN below the break-even price
  (lone_hours()): it is worth next to nothing either way, and locking the
  battery for that one hour costs the inverter two writes (a Growatt's
  hold on and off, a Kostal's min SoC up and down). Only with room for the
  whole hour below the ceiling, on top of everything already planned.
Node-RED inputs not carried over because PwMngt doesn't have an
abstracted equivalent yet, or because they're honestly unused:
(none -- every input this function's result actually depends on now has
a PwMngt source, see the module's own _run()).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import event, restore_state
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTITY_MAP,
    DEFAULT_BATTERY_FACTOR,
    DEFAULT_PRICE_DIFFERENCE,
    DEPENDENCY_STROMLIGNING,
    DOMAIN,
    ENTITY_KEY_PV_FORECAST_TOMORROW,
)
from ..devices import pv_device_info
from ..helpers.state_helper import read_float_state
from ..properties import hub_properties, pv_properties
from ..select import signal_set_battery_command
from .battery_car_room import MIN_SHARE, average_price, pick_hours, share_of, shares_differ
from .car_battery import signal_car_battery_ended
from .power_budget import get_budget, signal_car_hours

LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Attributes. Each notes its Node-RED attribute name on
# sensor.pv_battery_charge.
# ---------------------------------------------------------------------------

_MANUAL_ATTRIBUTES = (
    "manual_target",
    "manual_night",
    "auto_charge_target",
    "auto_status",
    # Issue #160: the sale the automation's plan would have made -- the
    # battery card warns that a manual target gives it up.
    "auto_sale_hours",
    "auto_sale_kwh",
    "auto_sale_profit",
)

PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES: list[str] = [
    # Issue #187: today's grid charged plan -- set at midnight when last
    # night's plan charges from the grid ("yes_tomorrow" -> "yes_today"):
    # that day, the evening hours 17-23 (covered_hours) and the daytime
    # hours 06-16 (day_hours) it covers from the battery. Kept when the
    # charge ends and when the next plan is made, so battery_hold covers
    # the tenants only in those hours, and only on such a day.
    "today_covered_date",
    "today_covered_hours",
    "today_day_hours",
    # Issue #197: the hours today the last plan before midnight sells the sun
    # straight to the grid in (pv_direct_hours, #174) -- no solar charging of
    # a car then. Kept like the above.
    "today_direct_date",
    "today_direct_hours",
    # Issue #187: the tenants' share of tonight's charge for the battery
    # card (_tenants_attributes()) -- listed here so a restart keeps them.
    "tenants_source",
    "tenants_expected_kwh",
    "tenants_soc",
    "tenants_kwh",
    # Average price (kr/kWh) of the cheapest hours picked for grid
    # charging, and of the most expensive evening hours they're compared
    # against. Old: "gns_billigste_timer" / "gns_dyreste_timer".
    "avg_cheapest_hours",
    "avg_most_expensive_hours",
    # avg_most_expensive_hours - avg_cheapest_hours. Old: "forskel_pris".
    "price_difference",
    # Whether tomorrow's hour N (0-23) is one of the cheapest hours picked
    # for grid charging. Old: "hour0".."hour23" (no underscore).
    *[f"hour_{hour}" for hour in range(24)],
    # Issue #24: tonight's planned hours data/battery_charge_level.py's
    # night plan (#22) skipped, and the unplanned ones it charged in after
    # the plan -- for the battery card. Cleared with every new plan.
    "skipped_hours",
    "extended_hours",
    # Issue #24: how tonight's plan ended (target reached, or stopped at
    # 16:55) -- {"finished", "target_reached", "target", "hours",
    # "skipped_hours", "extended_hours"}. Kept after the reset to
    # "not_calculated", so the card can show it until a new decision is
    # made (every new plan, postpone and midnight clear it).
    "last_charge",
    # Issue #37: data/battery_charge_level.py's charge watchdog --
    # {"retries", "max_retries", "failed"}, for the battery card.
    "charge_watchdog",
    # Issue #43: tonight's grid charge goes to this SoC (%) -- target minus
    # what tomorrow's PV is expected to add (see module docstring) -- and
    # the cautious PV surplus (kWh) it is based on. Carried into
    # "yes_today" at midnight.
    "charge_target",
    "expected_pv_surplus",
    # Issue #174: tomorrow's cautious PV surplus sold straight to the grid
    # instead of filling the battery (kWh), the hours it comes in, the sale
    # price an hour must reach for it (kr/kWh), and the points (%) the
    # charge target was raised by to fill its room from the grid.
    # expected_pv_surplus is then only the part the battery keeps room for.
    "pv_direct_kwh",
    "pv_direct_hours",
    "pv_direct_price",
    "pv_direct_fill",
    # DIFF (Claus 2026-11-20): the highest SoC (%) the automation plans
    # tonight's charge to -- 100 before a dark day, else 95.
    "charge_ceiling",
    # Issue #141: tonight's charge goes to full_charge_soc (100 % less the
    # room tomorrow's PV surplus fills) because the charge hours cost at
    # most the user's price (their average,
    # kr/kWh) -- see module docstring. Carried into "yes_today".
    "full_charge",
    "full_charge_soc",
    "full_charge_price",
    # Issue #50: the price an evening hour must reach to be worth charging
    # for (kr/kWh), those hours 17-23 tomorrow, the hours the charge covers
    # (those plus always 17-21), and the energy (kWh) the battery is
    # expected to cover in them. Carried into "yes_today".
    "break_even_price",
    "worth_hours",
    "covered_hours",
    "covered_kwh",
    # Issue #214: the points (%) the charge keeps on top of covered_kwh for
    # an evening above the average (part of evening_reserve_soc).
    "evening_extra_soc",
    # Issue #198: the night hours a car charges in, and how much of a normal
    # charge hour they leave the battery ("2" -> 0.33). None without a car.
    "charge_hour_shares",
    # Issue #59: tomorrow's daytime hours 06-16 worth charging for, the
    # energy (kWh) the battery is expected to cover in them, and the SoC
    # (%) the battery keeps for the evening in them (data/battery_data.py).
    "day_hours",
    "day_kwh",
    "evening_reserve_soc",
    # Issue #70: the floor (%) in those daytime hours -- the evening
    # reserve less what tomorrow's PV surplus is expected to refill.
    "day_floor_soc",
    # Issue #163: the floor (%) of each of those hours (same order) -- the
    # whole evening reserve once the PV has nothing more to refill.
    "day_floors",
    # Issue #64: tomorrow's hours the battery sells in, the SoC (%) each of
    # them stops at (same order), the energy (kWh) expected sold and the
    # expected profit (kr). Carried into "yes_today" (data/battery_data.py).
    "sale_hours",
    "sale_floors",
    "sale_kwh",
    # Issue #163: the part of sale_kwh that is tomorrow's PV.
    "sale_pv_kwh",
    "sale_profit",
    # Issue #166: the SoC (%) expected at midnight the charge hours were
    # counted from (None = from empty).
    "start_soc",
    # Issue #183: today's sale hours and the SoC (%) each stops at, as this
    # run revised them (today_sale_date = today), for data/battery_data.py --
    # None when the run changed nothing. sale_kept: what today's sale keeps
    # in all ({"hour", "kwh", "sale_price", "charge_price"} per hour) and
    # the day it belongs to, for the battery card.
    "today_sale_date",
    "today_sale_hours",
    "today_sale_floors",
    "sale_kept_date",
    "sale_kept",
    # Issue #75: today's remaining hours (before 17:00) a planned charge
    # hour moved to, the date they belong to (YYYY-MM-DD), and the planned
    # hours they replaced (tomorrow's hours, for the battery card).
    "today_charge_hours",
    "today_charge_date",
    "moved_from_hours",
    # Issue #75: what today's hours charge (SoC %, on top of the SoC when
    # the first of them starts) -- what the moved hours would have charged
    # tonight, never more than the plan's charge itself.
    "today_charge_pct",
    # Issue #168: today's charge hours from 21 (#159) that the night plan
    # skipped (#166: the cheaper hours ahead were enough) -- for the
    # battery card. Kept through a re-plan the same evening.
    "today_skipped_hours",
    # Issue #105: the user's own charge target (%) for one night, that
    # night (YYYY-MM-DD, the date it ends), and what the automation would
    # have chosen (charge target %, 0 = no grid charge, and its status).
    *_MANUAL_ATTRIBUTES,
]

PwM_BATTERY_CHARGE_DECISION_SENSORS: list[SensorEntityDescription] = [
    # Old key="pv_battery_charge" (sensor.pv_battery_charge), from Node-RED.
    # Old name="Battery charge"
    SensorEntityDescription(
        key="battery_charge_status",
        name="Battery charge status",
        icon="mdi:battery-charging-outline",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "not_calculated",    # Old: "Ikke beregnet"
            "yes_today",         # Old: "Ja (i dag)"
            "yes_tomorrow",      # Old: "Ja (i morgen)"
            "no_charge_needed",  # Old: "Nej (intet ladebehov)"
            "no_surplus",        # Old: "Nej (overskud)"
            "no_price",          # Old: "Nej (pris)"
            "no_deferred",       # Old: "Nej (udskudt)"
            "no_manual",         # Issue #105: no grid charge tonight, chosen by the user.
        ],
    ),
]

# Node-RED fallbacks for inputs that are missing/unknown.
_NUM_MOST_EXPENSIVE_HOURS = 5
_BATTERY_MAX_CHARGE_FALLBACK = 3000.0  # W
_CHARGE_POWER_UTILIZATION = 0.75
_PRICE_DIFFERENCE_FALLBACK = float(DEFAULT_PRICE_DIFFERENCE)
_CHARGETIME_SAFETY_MARGIN = 1.10
# Issue #166: the hours planned on top of what the expected SoC at
# midnight needs -- an evening that uses more than its average.
_PLAN_RESERVE_HOURS = 1
_DAY_END_HOUR = 17  # Day window: hours 0-16, evening: 17-23.
# Issue #107: the share of Solcast's normal 08-16 forecast the night charge
# counts on (see the module docstring).
_CAUTIOUS_PV_FACTOR = 0.7

# consumption_data's evening_average covers 17-21; nighttime_average 17-24
# plus 00-06 -- the rest of it is spread evenly over those 9 hours.
_EVENING_HOURS = range(17, 21)
_LATE_EVENING_HOURS = range(21, 24)
_NIGHT_HOURS = 13
_REST_OF_NIGHT_HOURS = _NIGHT_HOURS - len(_EVENING_HOURS)

# Billing method (select.py, hub "billing_method") that means a fixed
# price -- no spot-price spread to exploit. Old: "Fastpris".
BILLING_METHOD_FIXED_PRICE = "Fixed price"
# battery_charge_status meaning "deferred" (Old: "Nej (udskudt)") -- see
# the module docstring's note on the initial_state check fix.
_STATUS_DEFERRED = "no_deferred"
_STATUS_NOT_CALCULATED = "not_calculated"
_STATUS_MANUAL_NO = "no_manual"  # Issue #105.
_STATUS_YES_TODAY = "yes_today"
_STATUS_YES_TOMORROW = "yes_tomorrow"
# Issue #187: today's grid charged plan -- a fact about a charge that has
# happened, so only midnight replaces it: kept when the charge ends, when
# the next plan is made, on "manual" and on a postpone (Claus 2026-12-14:
# a short auto -> manual -> auto at a restart cleared them, and the
# tenants weren't covered that evening).
_TODAY_COVERED_KEYS = (
    "today_covered_date",
    "today_covered_hours",
    "today_day_hours",
    "today_direct_date",
    "today_direct_hours",
)
# Issue #105: a manual target can still change the night that is running
# until this hour; the night's charge hours are 0-5.
_NIGHT_END_HOUR = 6
# Kept when a manual target changes the running night's plan.
_RUNTIME_ATTRIBUTES = (
    "skipped_hours",
    "extended_hours",
    "charge_watchdog",
    "last_charge",
    *_TODAY_COVERED_KEYS,
)

# battery_command (select.py) options meaning tonight's grid charge is
# running -- stopped when the charge is postponed (see _handle_postpone).
_ACTIVE_CHARGE_COMMANDS = frozenset(
    {"charge_now_25", "charge_now_50", "charge_now_75", "charge_now_100"}
)
_COMMAND_INTERNAL = "internal"  # Old: "Intern".

# Best-effort guess, NOT verified against a live Strømligning install
# (same caveat as the Growatt entries in const.py's
# INVERTER_CORE_AUTO_DETECT_NAMES) -- confirm against the entity registry
# on a real install and correct if it's wrong. Modelled on the already-
# confirmed "current_price_vat" translation_key for the current-price
# sensor (see config_flow.py's _AUTO_DETECT_SOURCES).
_STROMLIGNING_TOMORROW_TRANSLATION_KEY = "tomorrow_available_vat"

# Issue #59: the daytime hours (the hour starting at each) that count, and
# the highest SoC the charge may go to with them (data/battery_data.py's
# min_soc ceiling).
_DAY_HOURS = range(6, 17)
_DAY_CHARGE_CEILING = 95
# Issue #243: a lone hour between two covered hours is covered too when its
# price is at most this much (kr/kWh) below the break-even price.
_LONE_HOUR_MARGIN = 0.05
# DIFF (Claus 2026-11-20): when tomorrow's PV forecast 08-16 is at most
# this share of the average daytime consumption 08-16 (a dark day), the
# night charge may go all the way to 100 % -- the PV won't fill it anyway.
_LOW_PV_RATIO = 0.2
# DIFF (Claus 2026-11-30): a forecast only just above that share still
# counts as a dark day -- up to a kWh more PV won't fill the last 5 %.
_LOW_PV_TOLERANCE_KWH = 1.0
_LOW_PV_CHARGE_CEILING = 100
# Issue #105 (Claus 2026-11-20): a manual night target may always be 100 %.
_MANUAL_CHARGE_CEILING = 100
# Issue #161 (Claus 2026-12-02): the charge for a sale (#64) may go above
# the night's ceiling, up to this -- only the sale's own profit decides it.
_SALE_CHARGE_CEILING = 100
# DIFF (Claus 2026-11-26): a planned target at most this many points below
# the ceiling is rounded up to it -- the last 1-2 % costs next to nothing,
# and 99 % instead of 100 % only looks like a mistake.
_ROUND_UP_TO_CEILING_POINTS = 2
# Issue #141: the SoC (%) a full night charge fills up to, PV included.
_FULL_CHARGE_TARGET = 100

# Issue #64: the hours the battery may sell in (not 23, so a sale never
# runs over midnight into the next day's books), the charge loss the sale
# must pay for.
_SALE_HOURS = range(6, 23)
_SALE_CHARGE_LOSS = 0.10
# Issue #175 (Claus 2026-12-03): a sale that isn't worth its commands --
# each one costs EEPROM writes on a Growatt, and a "0.2 kWh, profit ~0 kr"
# line on the battery card only confuses (Kasper 2026-12-03). A sale
# earning less than this in all is not planned, and an hour selling less
# than this is left out, the rest planned again.
_SALE_MIN_PROFIT = 5.0
_SALE_MIN_HOUR_KWH = 0.5

# Issue #75: a planned charge hour moves to one of today's remaining hours
# before _DAY_END_HOUR only when that hour is at least this much cheaper
# (kr/kWh) -- the same minimum gain as battery_data's #71 plan.
_MOVE_MIN_GAIN = 0.10
# Issue #159: today's hours from this one on may take planned charge hours
# too (and add charge hours for a sale) -- the evening reserve covers
# 17-21 (#50), after that the battery is free. They charge towards the
# night's charge_target, as the night does.
TONIGHT_START_HOUR = 21
# Issue #181: less than this (kWh) in an hour is not worth planning for
# (fit_battery_hours()).
_MIN_FITTED_KWH = 0.05
# Issue #166: how many times plan_with_today_charge() plans before it
# settles for the first plan.
_TODAY_CHARGE_PASSES = 3
# Issue #170: a re-plan this early in an hour still counts the hour as one
# of today's -- the fixed 23:00 re-plan ("Kl 23") dropped the 23 o'clock
# charge hour the moment it began.
_CURRENT_HOUR_GRACE_MINUTES = 10

# Triggers.
_EVENING_WINDOW_START = (18, 0)
_EVENING_WINDOW_END = (23, 30)
# Issue #93: a changed price difference re-plans at once from when
# tomorrow's prices are out (~13:10) to the evening window's end -- but a
# "yes_today" (today's own plan) is left alone before this hour, as #75
# does, and a running grid charge is waited out, retrying this often.
_PRICE_CHANGE_KEEP_TODAY_UNTIL = (14, 0)
_PRICE_CHANGE_RETRY_SECONDS = 5 * 60
# Issue #198: re-planning for a car -- not in the last minutes before the
# plan becomes today's at midnight.
_CAR_REPLAN_DELAY_SECONDS = 60
_CAR_REPLAN_UNTIL = (23, 58)
_DAILY_TRIGGER_HOUR = 23  # Node-RED: inject "Kl 23", cron "00 23 * * *".
# Node-RED: inject "16:55", cron "55 16 * * *" -- see _handle_day_end().
_DAY_END_HOUR_MINUTE = (16, 55)
# (no periodic poll -- every trigger below is a real Node-RED wire)
# Don't recompute while forecast production tomorrow is below this, or
# while the status is already one of _SKIP_RECOMPUTE_STATUSES. Old: the
# "Prognose for imorgen" trigger-state's own constraints -- see module
# docstring.
_FORECAST_TOMORROW_THRESHOLD = 1.0
_SKIP_RECOMPUTE_STATUSES = {"not_calculated", "no_price", "no_deferred", _STATUS_MANUAL_NO}

# Hourly nudge (see module docstring). Node-RED: switch comparing against
# "Ikke beregnet"/"Ja (i dag)", then time-range-switch 539e00bafbeb80df.
_HOURLY_RECHECK_STATUSES = {_STATUS_NOT_CALCULATED, "yes_today"}

# What "yes_tomorrow" carries into "yes_today" at midnight besides the hour
# flags (issues #43, #50).
_CARRIED_TO_TODAY = frozenset(
    {
        "charge_target",
        "expected_pv_surplus",
        "pv_direct_kwh",
        "pv_direct_hours",
        "pv_direct_price",
        "pv_direct_fill",
        "charge_ceiling",
        "full_charge",
        "full_charge_soc",
        "full_charge_price",
        "break_even_price",
        "worth_hours",
        "covered_hours",
        "covered_kwh",
        "evening_extra_soc",
        "day_hours",
        "day_kwh",
        "evening_reserve_soc",
        "day_floor_soc",
        "day_floors",
        "sale_hours",
        "sale_floors",
        "sale_kwh",
        "sale_pv_kwh",
        "sale_profit",
        "start_soc",
        "tenants_source",
        "tenants_expected_kwh",
        "tenants_soc",
        "tenants_kwh",
        *_MANUAL_ATTRIBUTES,
    }
)
_HOURLY_RECHECK_WINDOW_START = (14, 0)
_HOURLY_RECHECK_WINDOW_END = (23, 30)
_HOURLY_RECHECK_FIRST_DELAY_SECONDS = 30
_HOURLY_RECHECK_SECOND_DELAY_SECONDS = 5


def signal_postpone_battery_charge(entry_id: str) -> str:
    """Dispatcher signal button.py's postpone_battery_charge button sends
    on press -- PwMngtBatteryChargeDecisionSensor listens and sets
    battery_charge_status to "no_deferred" (see module docstring)."""
    return f"{DOMAIN}_{entry_id}_postpone_battery_charge"


# What data/battery_charge_level.py reports about the current hour
# (signal_charge_hour_marked(), issue #24).
def signal_manual_charge_target(entry_id: str) -> str:
    """Issue #105: dispatcher signal from services.py -- the user's own
    charge target (%) for the night, or None to go back to the
    automation's."""
    return f"{DOMAIN}_{entry_id}_manual_charge_target"


HOUR_MARK_SKIPPED = "skipped"
HOUR_MARK_EXTENDED = "extended"
HOUR_MARK_CHARGED = "charged"


def signal_charge_hour_marked(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py sends after a run in
    which the night plan skipped the current hour, or a charge ran in it.
    Payload: (HOUR_MARK_*, hour 0-23, tonight -- True for one of today's
    charge hours, issue #168)."""
    return f"{DOMAIN}_{entry_id}_charge_hour_marked"


def signal_charge_watchdog(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py sends when its charge
    watchdog (issue #37) changes. Payload: the charge_watchdog dict."""
    return f"{DOMAIN}_{entry_id}_charge_watchdog"


def signal_battery_charge_target_reached(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py sends once the
    battery's SoC reaches its target while status is "yes_today" (Node-
    RED: the "SOC >= target" gate) -- PwMngtBatteryChargeDecisionSensor
    listens and resets status back to "not_calculated"."""
    return f"{DOMAIN}_{entry_id}_battery_charge_target_reached"


def auto_detect_tomorrow_prices_entity_id(
    hass: HomeAssistant, translation_key: str = _STROMLIGNING_TOMORROW_TRANSLATION_KEY
) -> str | None:
    """Find the single Strømligning entity exposing tomorrow's prices
    (binary_sensor, "prices" attribute when "on"). Only ever
    auto-detected -- see the module docstring. None unless exactly one
    match exists."""
    registry = er.async_get(hass)
    matches = [
        entry.entity_id
        for entry in registry.entities.values()
        if entry.platform == DEPENDENCY_STROMLIGNING
        and entry.translation_key == translation_key
    ]
    return matches[0] if len(matches) == 1 else None


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


@dataclass
class BatteryChargeInputs:
    """Everything one run reads from Home Assistant, already resolved to
    plain values (Node-RED fallbacks applied by the caller)."""

    # Tomorrow's hourly prices (kr/kWh), hour 0-23, already rounded to 2
    # decimals. Exactly 24 entries -- the caller fills a missing hour 23
    # (DST) the same way Node-RED did.
    prices_tomorrow: list[float]
    battery_max_charge_raw: float | None
    billing_method: str
    expected_solar_tomorrow_8_16: float | None
    day_consumption: float | None
    battery_size: float
    battery_target: float
    price_difference_threshold: float
    # The sensor's own current status, going into this run (Node-RED:
    # initial_state, see module docstring). Checked right after billing
    # method, before the surplus/price-difference branches.
    previous_status: str
    # Issue #43: the battery's minimum SoC (the lowest charge target).
    battery_min_soc: float = 0.0
    # Issue #50: consumption_data's night (17-06, without the chargers, and
    # as measured) and evening (17-21) averages (kWh), and tomorrow's PV
    # forecast 17-21 (kWh). None = unknown.
    night_consumption: float | None = None
    night_consumption_raw: float | None = None
    evening_consumption: float | None = None
    # Issue #140: consumption_data's 17-21 average without the chargers
    # (kWh). None = unknown.
    evening_consumption_adjusted: float | None = None
    # Issue #58: consumption_data's 21-24 average (without the chargers
    # when known, kWh). None = unknown.
    late_evening_consumption: float | None = None
    # Issue #59: consumption_data's hourly averages for _DAY_HOURS (without
    # the chargers) and tomorrow's normal PV forecast for the same hours
    # (kWh) -- lists in that order. None = unknown.
    day_hourly_consumption: list[float | None] | None = None
    pv_hourly_tomorrow: list[float | None] | None = None
    pv_forecast_17_21_tomorrow: float | None = None
    # Issue #64/#72: tomorrow's sale prices (what a sold kWh earns, kr/kWh, hour
    # 0-23; None = unknown) and the sale threshold (kr/kWh, 0 = off).
    sale_prices_tomorrow: list[float] | None = None
    sale_price_difference: float = 0.0
    # Issue #75: today's remaining whole hours before 17:00 (hour ->
    # kr/kWh, same price basis as prices_tomorrow) and today's date.
    prices_today_remaining: dict[int, float] | None = None
    today: str | None = None
    # Issue #105: the user's own charge target (%) for this night, or None
    # for the automation's own.
    manual_target: float | None = None
    # Issue #129: kWh of SoC per kWh the house takes from the battery
    # (pv_properties.battery_factor(), was the fixed TARGET_MARGIN).
    battery_factor: float = DEFAULT_BATTERY_FACTOR
    # Issue #186: kWh of SoC per kWh the battery sells to the grid
    # (pv_properties.battery_sale_factor()) -- only the sale uses it; None =
    # battery_factor.
    battery_sale_factor: float | None = None
    # Issue #141: the highest average charge price (kr/kWh, same price
    # basis as prices_tomorrow) for a full charge before a dark day, 0 = off.
    always_charge_price: float = 0.0
    # Issue #166: the SoC (%) the battery is expected to have at midnight
    # (expected_start_soc()), which the charge hours are counted from.
    # None = from empty, as Node-RED.
    start_soc: float | None = None
    # Issue #198: tomorrow's hours a car charges in -> how much of a normal
    # charge hour the main fuse leaves the battery (battery_car_room.py).
    charge_shares: dict[int, float] | None = None


def _average(values: list[float]) -> float:
    return sum(values) / len(values)


def cautious_pv_forecast(normal: float | None) -> float | None:
    """Issue #43/#107: tomorrow's 08-16 forecast taken cautiously --
    _CAUTIOUS_PV_FACTOR x Solcast's normal estimate (see the module
    docstring for why estimate10 is no longer used)."""
    if normal is None:
        return None
    return normal * _CAUTIOUS_PV_FACTOR


def partial_charge_target(
    battery_target: float, battery_size: float, expected_surplus: float | None, battery_min_soc: float
) -> float:
    """Issue #43: the SoC (%) tonight's grid charge goes to -- the part of
    target that tomorrow's expected PV surplus (kWh) doesn't cover,
    rounded up, at least battery_min_soc, at most battery_target. The full
    target while the surplus is unknown."""
    if expected_surplus is None or battery_size <= 0:
        return battery_target
    missing_pct = battery_target - max(expected_surplus, 0.0) / battery_size * 100
    return float(min(battery_target, max(battery_min_soc, math.ceil(missing_pct))))


def evening_hour_consumption(inputs: BatteryChargeInputs) -> dict[int, float]:
    """See evening_hourly_need() -- for tomorrow's evening."""
    return evening_hourly_need(
        night_consumption=inputs.night_consumption,
        night_consumption_raw=inputs.night_consumption_raw,
        evening_consumption=inputs.evening_consumption,
        evening_consumption_adjusted=inputs.evening_consumption_adjusted,
        late_evening_consumption=inputs.late_evening_consumption,
        pv_17_21=inputs.pv_forecast_17_21_tomorrow,
        battery_target=inputs.battery_target,
        battery_min_soc=inputs.battery_min_soc,
        battery_size=inputs.battery_size,
        battery_factor=inputs.battery_factor,
    )


# Issue #187 (Claus 2026-12-10): until a few hours of the tenants are
# measured (tenants_profile.py's preliminary day), the plan keeps this
# many SoC points for them, spread evenly over the hours 06-24 the
# battery may cover them in.
TENANTS_FALLBACK_POINTS = 10.0
# Issue #187: tenants_source on the plan -- besides pv_properties'
# "profile"/"preliminary": nothing measured yet, or left out of the plan.
TENANTS_SOURCE_FALLBACK = "fallback"
TENANTS_SOURCE_LEFT_OUT = "left_out"
_TENANTS_FALLBACK_HOURS = range(6, 24)
# Issue #187: tenants using more than this times the house are taken for
# a wrong meter, not tenants.
_TENANTS_MAX_HOUSE_RATIO = 3


def tenants_hourly_kwh(
    tenants: list[float] | None, battery_size: float, battery_factor: float
) -> list[float]:
    """Issue #187: the tenants' kWh for each hour 00-23 the plan counts
    with -- the profile's or preliminary day's, or TENANTS_FALLBACK_POINTS
    of the battery spread over _TENANTS_FALLBACK_HOURS while nothing is
    measured (None)."""
    if tenants is not None and len(tenants) == 24:
        return [max(0.0, float(value)) for value in tenants]
    if battery_size <= 0:
        return [0.0] * 24
    # The plan multiplies house kWh by battery_factor into SoC, so this is
    # exactly TENANTS_FALLBACK_POINTS of SoC.
    total = TENANTS_FALLBACK_POINTS / 100 * battery_size / battery_factor
    per_hour = total / len(_TENANTS_FALLBACK_HOURS)
    return [per_hour if hour in _TENANTS_FALLBACK_HOURS else 0.0 for hour in range(24)]


def add_tenants(
    inputs: "BatteryChargeInputs", hourly: list[float]
) -> "BatteryChargeInputs | None":
    """Issue #187: the consumption the plan counts with, plus the tenants'
    kWh for each hour 00-23 (tenants_hourly_kwh()) -- the night charge,
    the day and evening hours and the sale then make room for them, in
    every hour the battery covers the house. Only the plan: battery_data's
    floors (the house's reserve) keep their own, house-only averages.
    Averages that are unknown (None) stay unknown. None when the tenants
    are left out (more than _TENANTS_MAX_HOUSE_RATIO x the house)."""
    house = sum(value or 0.0 for value in inputs.day_hourly_consumption or []) + (
        inputs.night_consumption or 0.0
    )
    if house > 0 and sum(hourly) > _TENANTS_MAX_HOUSE_RATIO * house:
        # A wrongly picked main meter rather than tenants -- never let it
        # fill the battery every night.
        LOGGER.warning(
            "PwMngt: the tenants' expected %.1f kWh is above %d x the house's "
            "%.1f kWh -- left out of the plan; check Main meter power",
            sum(hourly),
            _TENANTS_MAX_HOUSE_RATIO,
            house,
        )
        return None

    def plus(value: float | None, hours) -> float | None:
        return None if value is None else round(value + sum(hourly[h] for h in hours), 3)

    night_hours = list(range(17, 24)) + list(range(0, 6))
    day_hourly = inputs.day_hourly_consumption
    if day_hourly is not None:
        day_hourly = [
            None if value is None else round(value + hourly[hour], 3)
            for hour, value in zip(_DAY_HOURS, day_hourly)
        ]
    return replace(
        inputs,
        day_consumption=plus(inputs.day_consumption, range(8, 16)),
        night_consumption=plus(inputs.night_consumption, night_hours),
        night_consumption_raw=plus(inputs.night_consumption_raw, night_hours),
        evening_consumption=plus(inputs.evening_consumption, range(17, 21)),
        evening_consumption_adjusted=plus(inputs.evening_consumption_adjusted, range(17, 21)),
        late_evening_consumption=plus(inputs.late_evening_consumption, range(21, 24)),
        day_hourly_consumption=day_hourly,
    )


def evening_hourly_need(
    night_consumption: float | None,
    night_consumption_raw: float | None,
    evening_consumption: float | None,
    late_evening_consumption: float | None,
    pv_17_21: float | None,
    battery_target: float,
    battery_min_soc: float,
    battery_size: float,
    battery_factor: float,
    evening_consumption_adjusted: float | None = None,
) -> dict[int, float]:
    """Issue #50: the energy (kWh) the battery is expected to cover in each
    hour 17-23 tomorrow. 17-21 is the evening average (scaled like the night
    average, without the chargers) minus tomorrow's PV 17-21; 21-24 gets the
    rest of the night average spread evenly over its 9 hours. While the
    averages are missing, the night is what the nightly target covers
    (without its margin and minimum SoC), spread evenly.

    DIFF (issue #58, Claus 2026-11-09): 21-24 is its own measured average
    when consumption_data has it (at most the rest of the night) -- the
    even spread underestimated it by ~30 % at Kasper's, whose house uses
    more before midnight than after.

    DIFF (issue #140, Claus 2026-11-27): 17-21 is its own average without
    the chargers in 17-21 when consumption_data has it. Scaling 17-21 by
    the whole night's share without the chargers cut ~27 % off Claus's
    evening, although his car only charges 00-06 -- the scaling is only
    the fallback until that average is measured."""
    night = night_consumption
    if night is None or night <= 0:
        night = max(battery_target - battery_min_soc, 0.0) / 100 * battery_size / battery_factor
        evening = night * len(_EVENING_HOURS) / _NIGHT_HOURS
        pv = 0.0
    else:
        raw = night_consumption_raw
        if evening_consumption_adjusted is not None and evening_consumption_adjusted >= 0:
            evening = evening_consumption_adjusted
        elif evening_consumption is not None and raw:
            evening = evening_consumption * night / raw
        else:
            evening = night * len(_EVENING_HOURS) / _NIGHT_HOURS
        evening = min(evening, night)
        pv = max(pv_17_21 or 0.0, 0.0)
    per_evening_hour = max(evening - pv, 0.0) / len(_EVENING_HOURS)
    per_late_hour = max(night - evening, 0.0) / _REST_OF_NIGHT_HOURS
    late = late_evening_consumption
    if late is not None and late >= 0 and night_consumption:
        per_late_hour = min(late, max(night - evening, 0.0)) / len(_LATE_EVENING_HOURS)
    hourly = {hour: per_evening_hour for hour in _EVENING_HOURS}
    hourly.update({hour: per_late_hour for hour in _LATE_EVENING_HOURS})
    return hourly


def worth_charging(
    prices_tomorrow: list[float], avg_charge_price: float, price_difference: float, hourly_kwh: dict[int, float]
) -> tuple[float, list[int], list[int], float]:
    """Issue #50: (break-even price, the hours 17-23 tomorrow at or above
    it, the hours the charge covers, the energy in kWh the battery covers
    in them). An hour is worth charging for when its price pays the charge
    price plus the price difference (no loss -- see the module
    docstring). When one is, the charge always
    covers 17-21 too -- see the module docstring."""
    break_even = round(avg_charge_price + price_difference, 2)
    worth = [hour for hour in sorted(hourly_kwh) if prices_tomorrow[hour] >= break_even]
    covered = sorted(set(worth) | set(_EVENING_HOURS)) if worth else []
    return break_even, worth, covered, sum(hourly_kwh[hour] for hour in covered)


def evening_extra_soc(
    prices_tomorrow: list[float],
    avg_charge_price: float,
    covered_hours: list[int],
    hourly_kwh: dict[int, float],
    battery_size: float,
    battery_factor: float,
    room_pct: float,
) -> int:
    """Issue #214: the points (%) the night charge keeps for an evening
    above the average -- one average hour 17-20, at most room_pct (what the
    plan leaves below the ceiling and battery_nightly_target). 0 when the charge doesn't cover the
    whole of 17-20, or when the hours 21-23, where what is left over is
    used, cost no more than the charge incl. _SALE_CHARGE_LOSS."""
    if battery_size <= 0 or not set(_EVENING_HOURS) <= set(covered_hours):
        return 0
    late_price = _average([prices_tomorrow[hour] for hour in _LATE_EVENING_HOURS])
    if late_price <= avg_charge_price / (1 - _SALE_CHARGE_LOSS):
        return 0
    hour_kwh = _average([hourly_kwh[hour] for hour in _EVENING_HOURS])
    extra = math.ceil(hour_kwh * battery_factor / battery_size * 100)
    return max(min(extra, math.floor(room_pct)), 0)


def worth_day_hours(
    prices_tomorrow: list[float],
    break_even: float,
    consumption: list[float | None] | None,
    pv: list[float | None] | None,
) -> tuple[list[int], float]:
    """Issue #59: (tomorrow's daytime hours at or above the break-even
    price where the house is expected to use more than PV gives, the
    energy in kWh the battery covers in them). Nothing while the hourly
    consumption is unknown."""
    if not consumption or len(consumption) != len(_DAY_HOURS):
        return [], 0.0
    pv_known = bool(pv) and len(pv) == len(_DAY_HOURS)
    hours: list[int] = []
    total = 0.0
    for index, hour in enumerate(_DAY_HOURS):
        used = consumption[index]
        if used is None:
            continue
        sun = (pv[index] or 0.0) if pv_known else 0.0
        need = max(used - sun, 0.0)
        if need > 0 and prices_tomorrow[hour] >= break_even:
            hours.append(hour)
            total += need
    return hours, total


def lone_hours(
    day_hours: list[int],
    covered_hours: list[int],
    prices_tomorrow: list[float],
    break_even: float,
    day_needs: dict[int, float],
) -> list[int]:
    """Issue #243: the daytime hours left out of the plan between two hours
    it covers (17 counts as the hour after 16) and at most
    _LONE_HOUR_MARGIN too cheap, dearest first -- see the module docstring.
    Two such hours in a row aren't lone."""
    covered = set(day_hours) | set(covered_hours)
    lone = [
        hour
        for hour in _DAY_HOURS
        if hour not in covered
        and hour - 1 in covered
        and hour + 1 in covered
        and day_needs.get(hour, 0.0) > 0
        and round(break_even - prices_tomorrow[hour], 4) <= _LONE_HOUR_MARGIN
    ]
    return sorted(lone, key=lambda hour: (-prices_tomorrow[hour], hour))


@dataclass
class FittedHours:
    """Issue #181: the hours the battery's room covers tomorrow -- the
    daytime hours and the evening hours (17-23, in time order), with the
    kWh it covers in each group."""

    day_hours: list[int]
    day_kwh: float
    evening_hours: list[int]
    evening_kwh: float


def fit_battery_hours(
    day_hours: list[int],
    evening_hours: list[int],
    prices_tomorrow: list[float],
    day_needs: dict[int, float],
    evening_needs: dict[int, float],
    room_kwh: float,
    energy_cost: float = 0.0,
) -> FittedHours:
    """Issue #104/#181: the daytime and evening hours the battery's room
    (kWh) covers. All of them when they fit. Otherwise the split between
    day and evening that saves the most -- each kWh its hour's price less
    energy_cost (kr per kWh the house gets) -- whatever the time of day:
    the evening no longer takes its share before the day (Torsten
    2026-12-07: 07-08 at 6.2-7.2 kr bought from the grid while 80 % was
    kept for 17-20 at 3.5-4.2 kr).

    The battery discharges in time order: the evening is free from 17:00
    (Node-RED's FRI_17_21), so it covers the evening hours from the first
    one on, the last of them perhaps in part. The evening is therefore
    weighed as a whole -- a cheap 17 is worth taking for dearer hours after
    it (taken one hour at a time, 17 at 2.6 kr kept 18-20 at 3.9-4.3 kr
    from the battery and gave it to 07-12 at 2.7-3.3 kr)."""
    evenings = sorted(evening_hours)
    evening_total = sum(evening_needs.get(h, 0.0) for h in evenings)
    day_total = sum(day_needs.get(h, 0.0) for h in day_hours)
    if day_total + evening_total <= room_kwh:
        return FittedHours(
            day_hours=list(day_hours),
            day_kwh=day_total,
            evening_hours=evenings,
            evening_kwh=evening_total,
        )
    room = max(room_kwh, 0.0)
    dearest_days = sorted(
        (hour for hour in day_hours if day_needs.get(hour, 0.0) > 0),
        key=lambda h: (-prices_tomorrow[h], h),
    )
    # The shares worth trying: the evening up to the end of each hour, and
    # what the dearest daytime hours leave of the room.
    shares = {0.0, room}
    used = 0.0
    for hour in evenings:
        used += evening_needs.get(hour, 0.0)
        shares.add(used)
    used = 0.0
    for hour in dearest_days:
        used += day_needs[hour]
        shares.add(room - used)

    best: tuple[float, dict[int, float], dict[int, float]] | None = None
    # The largest evening share first, so it wins when two save the same.
    for share in sorted({min(s, evening_total) for s in shares if 0 <= s <= room}, reverse=True):
        evening = _fill_evening_hours(evenings, evening_needs, share)
        day = _fill_day_hours(dearest_days, day_needs, room - share)
        saved = sum(
            energy * (prices_tomorrow[hour] - energy_cost)
            for hour, energy in [*evening.items(), *day.items()]
        )
        if best is None or saved > best[0] + 1e-9:
            best = (saved, day, evening)
    _saved, chosen_day, chosen_evening = best  # type: ignore[misc]
    return FittedHours(
        day_hours=sorted(chosen_day),
        day_kwh=sum(chosen_day.values()),
        evening_hours=sorted(chosen_evening),
        evening_kwh=sum(chosen_evening.values()),
    )


def _fill_evening_hours(hours: list[int], needs: dict[int, float], kwh: float) -> dict[int, float]:
    """Issue #181: hour -> kWh covered when the evening has kwh -- in time
    order, as the battery is free to discharge."""
    filled: dict[int, float] = {}
    left = kwh
    for hour in hours:
        energy = min(needs.get(hour, 0.0), left)
        if left <= _MIN_FITTED_KWH:
            break
        filled[hour] = energy
        left -= energy
    return filled


def _fill_day_hours(dearest: list[int], needs: dict[int, float], kwh: float) -> dict[int, float]:
    """Issue #104/#181: hour -> kWh covered when the daytime hours (dearest
    first) share kwh. An hour that doesn't fit whole gets what is left when
    no chosen daytime hour comes after it -- the battery stops at the
    evening's reserve in it (Torsten 2026-12-07: 08 at 7.17 kr skipped for
    the cheaper 09-10); otherwise it would take what the later, dearer
    hours were chosen for, so it is skipped."""
    filled: dict[int, float] = {}
    left = kwh
    for hour in dearest:
        if left <= _MIN_FITTED_KWH:
            break
        need = needs[hour]
        if need > left and any(later > hour for later in filled):
            continue
        filled[hour] = min(need, left)
        left -= filled[hour]
    return filled


def day_hour_needs(
    consumption: list[float | None] | None, pv: list[float | None] | None
) -> dict[int, float]:
    """Issue #64: the energy (kWh) the battery is expected to cover in each
    _DAY_HOURS hour tomorrow -- the house's average minus the normal PV
    forecast, as worth_day_hours(). Empty while the consumption is unknown."""
    if not consumption or len(consumption) != len(_DAY_HOURS):
        return {}
    pv_known = bool(pv) and len(pv) == len(_DAY_HOURS)
    needs: dict[int, float] = {}
    for index, hour in enumerate(_DAY_HOURS):
        used = consumption[index]
        if used is None:
            continue
        sun = (pv[index] or 0.0) if pv_known else 0.0
        needs[hour] = max(used - sun, 0.0)
    return needs


def day_floors(
    day_hours: list[int],
    evening_reserve: float,
    refill_pct: float,
    consumption: list[float | None] | None,
    pv: list[float | None] | None,
    battery_min_soc: float,
) -> list[int]:
    """Issue #163: the floor (%) of each daytime hour (same order) -- the
    evening reserve less the part of refill_pct (what tomorrow's PV surplus
    fills before the evening) still to come after that hour, shared out by
    the normal hourly forecast's surplus. After the last hour with a PV
    surplus nothing refills the battery, so the floor is the whole evening
    reserve (Rene 2026-12-02: down to 10 % in 15-17 as well). Without the
    hourly forecast, every hour gets the lowest floor (as before #163)."""
    lowest = max(battery_min_soc, evening_reserve - refill_pct)
    surplus: dict[int, float] = {}
    if consumption and pv and len(consumption) == len(_DAY_HOURS) and len(pv) == len(_DAY_HOURS):
        for index, hour in enumerate(_DAY_HOURS):
            used = consumption[index]
            sun = pv[index]
            if used is not None and sun is not None:
                surplus[hour] = max(sun - used, 0.0)
    total = sum(surplus.values())
    if total <= 0 or refill_pct <= 0:
        return [math.ceil(lowest) for _hour in day_hours]
    floors = []
    for hour in day_hours:
        later = sum(energy for h, energy in surplus.items() if h > hour)
        floors.append(math.ceil(max(lowest, evening_reserve - refill_pct * later / total)))
    return floors


@dataclass
class PvForSale:
    """Issue #163: tomorrow's PV surplus beyond the house's own plan, which
    the sale may sell -- kWh it delivers in all, what it would have earned
    sent straight to the grid (kr/kWh, the sale prices of the hours it
    comes in, weighted by the surplus) and the kWh in the battery before
    each hour (hour -> kWh; 17-23 have it all)."""

    kwh: float
    cost: float
    ready: dict[int, float]


def pv_for_sale(
    expected_surplus: float | None,
    house_pct: float,
    consumption: list[float | None] | None,
    pv: list[float | None] | None,
    sale_prices: list[float],
    battery_size: float,
    battery_factor: float,
) -> PvForSale | None:
    """Issue #163 (Claus 2026-12-02): the part of tomorrow's cautious PV
    surplus (kWh into the battery) above house_pct -- the points the
    house's own plan counts on it for, refilled first -- shared out over
    the hours by the normal hourly forecast's surplus, scaled to the
    cautious total, so a sale hour only sells PV that is in the battery by
    then. None without a surplus to sell or the hourly forecast."""
    if expected_surplus is None or expected_surplus <= 0 or battery_size <= 0:
        return None
    if not consumption or not pv or len(consumption) != len(_DAY_HOURS) or len(pv) != len(_DAY_HOURS):
        return None
    surplus: dict[int, float] = {}
    for index, hour in enumerate(_DAY_HOURS):
        used, sun = consumption[index], pv[index]
        if used is not None and sun is not None and sun > used:
            surplus[hour] = sun - used
    total = sum(surplus.values())
    house_kwh = max(house_pct, 0.0) / 100 * battery_size
    extra = (expected_surplus - house_kwh) / battery_factor
    if total <= 0 or extra <= 0.05:
        return None
    scale = expected_surplus / total
    ready: dict[int, float] = {}
    arrived = 0.0
    for hour in range(24):
        ready[hour] = min(max(arrived - house_kwh, 0.0) / battery_factor, extra)
        arrived += surplus.get(hour, 0.0) * scale
    cost = sum(sale_prices[hour] * energy for hour, energy in surplus.items()) / total
    return PvForSale(kwh=extra, cost=cost, ready=ready)


@dataclass
class DirectPv:
    """Issue #174: tomorrow's cautious PV surplus split by what it is worth
    -- kWh the battery keeps room for (reserved), kWh sold straight to the
    grid instead (direct, in direct_hours), the sale price an hour's PV
    must reach to be sold directly (price), and the normal hourly forecast
    with the direct hours' surplus taken out (pv_kept), for the functions
    that share the kept surplus out over the hours."""

    reserved: float | None
    direct: float
    direct_hours: list[int]
    price: float | None
    pv_kept: list[float | None] | None


def direct_sale_pv(
    expected_surplus: float | None,
    consumption: list[float | None] | None,
    pv: list[float | None] | None,
    sale_prices: list[float] | None,
    price: float | None,
) -> DirectPv:
    """Issue #174 (Claus 2026-12-03): the PV that fills the battery is worth
    at least what it sells for in the hour it comes in. In an hour whose
    sale price is at least price (the night's charge price plus a margin),
    it pays to charge that room from the grid tonight and sell the PV
    instead (Rene 2026-12-03: charged at 2.45 kr, PV sold at 4.6-6.7 kr,
    about 25 kr lost charging only to 52 %). The cautious surplus is shared
    out over the hours by the normal hourly forecast's surplus, as
    pv_for_sale() does. Everything is kept (as before #174) while
    something is unknown -- the order of the hours is not counted on."""
    kept_all = DirectPv(expected_surplus, 0.0, [], price, pv)
    if (
        expected_surplus is None
        or expected_surplus <= 0
        or price is None
        or not sale_prices
        or len(sale_prices) != 24
        or not consumption
        or not pv
        or len(consumption) != len(_DAY_HOURS)
        or len(pv) != len(_DAY_HOURS)
    ):
        return kept_all
    surplus: dict[int, float] = {}
    for index, hour in enumerate(_DAY_HOURS):
        used, sun = consumption[index], pv[index]
        if used is not None and sun is not None and sun > used:
            surplus[hour] = sun - used
    total = sum(surplus.values())
    direct_hours = sorted(hour for hour in surplus if sale_prices[hour] >= price)
    if total <= 0 or not direct_hours:
        return kept_all
    direct = expected_surplus * sum(surplus[hour] for hour in direct_hours) / total
    pv_kept: list[float | None] = [
        min(sun, used) if hour in direct_hours and sun is not None and used is not None else sun
        for hour, used, sun in zip(_DAY_HOURS, consumption, pv)
    ]
    return DirectPv(expected_surplus - direct, direct, direct_hours, price, pv_kept)


def plan_sale(
    sale_prices: list[float],
    charge_price: float,
    threshold: float,
    max_power_kw: float,
    house_kwh: dict[int, float],
    room_kwh: float,
    candidates: list[int],
    pv: PvForSale | None = None,
) -> tuple[list[int], float, float, dict[int, float], float]:
    """Issue #64: (the sale hours, kWh sold in all, expected profit in kr,
    kWh sold per hour, issue #163: kWh of it from the grid). An hour counts
    when its sale price minus what a sold kWh cost (charge_price plus the
    charge loss) is at least threshold; the best first, each at most
    max_power_kw for an hour minus the house's own use in it, until
    room_kwh is used. Issue #163: tomorrow's PV beyond the house's plan
    (pv) is sold the same way, its cost being what it would have earned
    sent straight to the grid -- in the dearest hours, but never more by an
    hour than is in the battery before it (pv.ready)."""
    loss = 1 - _SALE_CHARGE_LOSS
    options = [(sale_prices[hour] - charge_price / loss, hour, "grid") for hour in candidates]
    if pv is not None:
        options += [(sale_prices[hour] - pv.cost / loss, hour, "pv") for hour in candidates]
    grid_left = room_kwh
    pv_left = pv.kwh if pv is not None else 0.0
    sold: dict[int, float] = {}
    pv_sold: dict[int, float] = {}
    profit = 0.0
    for margin, hour, source in sorted(options, key=lambda o: (-o[0], o[1], o[2])):
        if margin < threshold:
            break
        energy = max(max_power_kw - house_kwh.get(hour, 0.0) - sold.get(hour, 0.0), 0.0)
        if source == "grid":
            energy = min(energy, grid_left)
        else:
            # The PV sold by the end of each hour from this one on must have
            # come in before it.
            room = min(
                pv.ready[later] - sum(e for h, e in pv_sold.items() if h <= later)
                for later in range(hour, 24)
            )
            energy = min(energy, pv_left, max(room, 0.0))
        if energy <= 0.05:
            continue
        sold[hour] = sold.get(hour, 0.0) + energy
        profit += energy * margin
        if source == "grid":
            grid_left -= energy
        else:
            pv_sold[hour] = pv_sold.get(hour, 0.0) + energy
            pv_left -= energy
    hours = sorted(sold)
    total = sum(sold.values())
    return hours, total, profit, sold, total - sum(pv_sold.values())


def sale_floors(
    hours: list[int],
    house_kwh: dict[int, float],
    covered: list[int],
    battery_min_soc: float,
    battery_size: float,
    sold: dict[int, float] | None = None,
    battery_factor: float = DEFAULT_BATTERY_FACTOR,
    sale_factor: float | None = None,
    evening_extra: int = 0,
) -> list[int]:
    """Issue #64: the SoC (%) each sale hour stops at -- what the house
    still needs from the battery in the planned hours after it (the
    covered day and evening hours) and what the later sale hours sell, on
    top of the minimum SoC. Issue #186: the house's kWh at battery_factor,
    the sold kWh at sale_factor (None = battery_factor). Issue #214: a
    sale with evening hours after it leaves evening_extra points too."""
    floors = []
    sold = sold or {}
    sale_factor = sale_factor or battery_factor
    for hour in hours:
        later = sum(house_kwh.get(h, 0.0) for h in covered if h > hour) * battery_factor
        later += sum(energy for h, energy in sold.items() if h > hour) * sale_factor
        extra = evening_extra if hour < _EVENING_HOURS[-1] else 0
        floors.append(
            min(
                _DAY_CHARGE_CEILING,
                int(battery_min_soc + math.ceil(later / battery_size * 100)) + extra,
            )
        )
    return floors


@dataclass(frozen=True)
class ChargeHourCost:
    """Issue #166: what moving a planned charge hour to today costs besides
    the charge -- the grid kWh one charge hour buys for the battery, the
    house's kWh in each planned hour (tomorrow) and in each of today's
    hours, all bought from the grid while it charges, and the price
    (kr/kWh) of the battery's energy the house uses instead."""

    charge_kwh: float
    house_planned: dict[int, float]
    house_today: dict[int, float]
    battery_price: float


def move_gain(
    planned: tuple[int, float], today: tuple[int, float], cost: ChargeHourCost | None
) -> float:
    """Issue #75/#166: kr saved per kWh charged by charging in today's hour
    instead of the planned one -- the price difference, plus the house's
    consumption in each hour: bought from the grid in the hour that
    charges, covered by the battery in the one that doesn't."""
    (planned_hour, planned_price), (today_hour, today_price) = planned, today
    if cost is None or cost.charge_kwh <= 0:
        return planned_price - today_price
    house_planned = cost.house_planned.get(planned_hour, 0.0)
    house_today = cost.house_today.get(today_hour, 0.0)
    gain = (
        cost.charge_kwh * (planned_price - today_price)
        + house_planned * (planned_price - cost.battery_price)
        - house_today * (today_price - cost.battery_price)
    )
    return gain / cost.charge_kwh


def charge_hour_cost(
    inputs: BatteryChargeInputs, battery_max_charge: float, charge_price: float
) -> ChargeHourCost:
    """Issue #166: ChargeHourCost from the averages -- tomorrow 00-06 an
    even share of the night beyond 17-24, 06-17 day_hour_needs() (PV
    taken off); today the day hours' average, and 21-24 an even share of
    the late evening. The battery's energy costs the charge price plus the
    charge loss."""
    house_planned: dict[int, float] = {}
    evening = (
        inputs.evening_consumption_adjusted
        if inputs.evening_consumption_adjusted is not None
        else inputs.evening_consumption
    )
    if inputs.night_consumption is not None and evening is not None and inputs.late_evening_consumption is not None:
        rest = max(inputs.night_consumption - evening - inputs.late_evening_consumption, 0.0)
        house_planned.update({hour: rest / _NIGHT_END_HOUR for hour in range(_NIGHT_END_HOUR)})
    house_planned.update(day_hour_needs(inputs.day_hourly_consumption, inputs.pv_hourly_tomorrow))
    house_today: dict[int, float] = day_hour_needs(inputs.day_hourly_consumption, None)
    if inputs.late_evening_consumption is not None:
        house_today.update(
            {hour: inputs.late_evening_consumption / len(_LATE_EVENING_HOURS) for hour in _LATE_EVENING_HOURS}
        )
    return ChargeHourCost(
        charge_kwh=battery_max_charge / 1000,
        house_planned=house_planned,
        house_today=house_today,
        battery_price=charge_price * inputs.battery_factor,
    )


def move_to_today(
    charge_hours: list[tuple[int, float]],
    prices_today: dict[int, float],
    cost: ChargeHourCost | None = None,
) -> tuple[list[tuple[int, float]], list[tuple[int, float]], list[int]]:
    """Issue #75: (the planned hours kept, today's hours they moved to,
    the planned hours replaced). The dearest planned hour first goes to the
    one of today's remaining hours it gains most by (move_gain()), when
    that is at least _MOVE_MIN_GAIN; one planned hour per today hour."""
    kept: list[tuple[int, float]] = []
    today = dict(prices_today)
    moved_to: list[tuple[int, float]] = []
    moved_from: list[int] = []
    for planned in sorted(charge_hours, key=lambda item: item[1], reverse=True):
        best = max(
            today.items(),
            key=lambda item: (move_gain(planned, item, cost), -item[1]),
            default=None,
        )
        if best is not None and move_gain(planned, best, cost) >= _MOVE_MIN_GAIN - 1e-9:
            moved_from.append(planned[0])
            moved_to.append(best)
            del today[best[0]]
        else:
            kept.append(planned)
    return kept, sorted(moved_to, key=lambda item: item[1]), moved_from


def night_charge_ceiling(pv_forecast_8_16: float | None, day_consumption: float | None) -> int:
    """The highest SoC (%) tonight's grid charge is planned to: 95, or 100
    when tomorrow's PV forecast 08-16 (Solcast's normal estimate) is at
    most _LOW_PV_RATIO of the average daytime consumption 08-16 plus
    _LOW_PV_TOLERANCE_KWH -- both must be known (see _DAY_CHARGE_CEILING)."""
    if pv_forecast_8_16 is None or day_consumption is None or day_consumption <= 0:
        return _DAY_CHARGE_CEILING
    if pv_forecast_8_16 <= day_consumption * _LOW_PV_RATIO + _LOW_PV_TOLERANCE_KWH:
        return _LOW_PV_CHARGE_CEILING
    return _DAY_CHARGE_CEILING


def full_charge_price(always_charge_price: float, charge_hours: list[tuple[float, float]]) -> float | None:
    """Issue #141: the average price (kr/kWh) of the cheapest hours a
    charge to _FULL_CHARGE_TARGET needs -- (price, share) -- when it is at
    most the user's price (0 = off). Else None."""
    if always_charge_price <= 0 or not charge_hours:
        return None
    average = round(average_price(charge_hours), 2)
    return average if average <= always_charge_price else None


def full_charge_soc(expected_surplus: float | None, battery_size: float, battery_min_soc: float) -> float | None:
    """Issue #141: the SoC (%) a full night charge goes to -- room left for
    tomorrow's expected PV surplus (kWh, the cautious one) below
    _FULL_CHARGE_TARGET, counted as partial_charge_target() does. None
    while the surplus is unknown, so the rule never charges on a guess.
    Issue #224: at most _ROUND_UP_TO_CEILING_POINTS short of full is full --
    only then does the battery balance (#218)."""
    if expected_surplus is None or battery_size <= 0:
        return None
    soc = partial_charge_target(_FULL_CHARGE_TARGET, battery_size, expected_surplus, battery_min_soc)
    if soc >= _FULL_CHARGE_TARGET - _ROUND_UP_TO_CEILING_POINTS:
        return float(_FULL_CHARGE_TARGET)
    return soc


def effective_max_charge(battery_max_charge_raw: float | None) -> float:
    """The charge power (W) the hour count is based on -- the battery's
    max charge effect, only partly used (Node-RED's own factor)."""
    raw = battery_max_charge_raw if battery_max_charge_raw is not None else _BATTERY_MAX_CHARGE_FALLBACK
    return raw * _CHARGE_POWER_UTILIZATION


def expected_start_soc(
    soc: float | None,
    now_hour: int,
    now_minute: int,
    day_hourly_consumption: list[float | None] | None,
    evening_consumption: float | None,
    late_evening_consumption: float | None,
    battery_size: float,
    battery_factor: float,
    battery_min_soc: float,
    charge_hours: Collection[int] = (),
    sale_floors: dict[int, float] | None = None,
    hold_floors: dict[int, float] | None = None,
) -> float | None:
    """Issue #166: the SoC (%) expected at midnight -- the SoC now minus
    the house's average consumption for the rest of today (no PV counted),
    at least battery_min_soc. None when something is unknown, so the hours
    are counted from empty. Today's own charge_hours use nothing from the
    battery -- the grid covers the house while it charges, and the charge
    itself is counted by the hours planned -- and in each of today's sale
    hours (hour -> the floor the sale stops at) the battery goes down to
    the floor (Claus 2026-12-03). In the other hours the battery never goes
    below battery_data's min SoC for the hour (hold_floors, hour -> %):
    the grid covers the house from there. Claus 2026-12-07: night
    protection held the battery at 48 % from 21:00, the plan counted on
    26 % at midnight, so it planned two charge hours too many for the
    house and left the sale only the dearer ones."""
    path = expected_soc_path(
        soc,
        now_hour,
        now_minute,
        day_hourly_consumption,
        evening_consumption,
        late_evening_consumption,
        battery_size,
        battery_factor,
        charge_hours,
        sale_floors,
        hold_floors,
    )
    if path is None:
        return None
    expected = path[-1].soc_end if path else soc
    return max(battery_min_soc, expected)  # type: ignore[type-var]


@dataclass(frozen=True)
class SocPathHour:
    """Issue #183: one of today's remaining hours in expected_soc_path()."""

    hour: int
    soc_start: float  # SoC (%) when the hour starts -- now, for the current hour
    soc_end: float
    house_kwh: float  # the house's expected use in the hour (the part left of the current one)


def expected_soc_path(
    soc: float | None,
    now_hour: int,
    now_minute: int,
    day_hourly_consumption: list[float | None] | None,
    evening_consumption: float | None,
    late_evening_consumption: float | None,
    battery_size: float,
    battery_factor: float,
    charge_hours: Collection[int] = (),
    sale_floors: dict[int, float] | None = None,
    hold_floors: dict[int, float] | None = None,
) -> list[SocPathHour] | None:
    """Issue #166/#183: the SoC expected hour by hour for the rest of today
    -- see expected_start_soc(), which takes the last hour's end (no lower
    bound here). None when something is unknown."""
    if soc is None or battery_size <= 0 or evening_consumption is None or late_evening_consumption is None:
        return None
    per_hour: dict[int, float] = {hour: evening_consumption / len(_EVENING_HOURS) for hour in _EVENING_HOURS}
    per_hour.update({hour: late_evening_consumption / len(_LATE_EVENING_HOURS) for hour in _LATE_EVENING_HOURS})
    if now_hour < _DAY_END_HOUR:
        if day_hourly_consumption is None or len(day_hourly_consumption) != len(_DAY_HOURS):
            return None
        if any(day_hourly_consumption[index] is None for index, hour in enumerate(_DAY_HOURS) if hour >= now_hour):
            return None
        per_hour.update(
            {hour: float(day_hourly_consumption[index]) for index, hour in enumerate(_DAY_HOURS)}  # type: ignore[arg-type]
        )
    left = 1 - now_minute / 60
    floors = sale_floors or {}
    holds = hold_floors or {}
    expected = soc
    path: list[SocPathHour] = []
    for hour in sorted(set(per_hour) | set(floors)):
        if hour < now_hour:
            continue
        before = expected
        kwh = per_hour.get(hour, 0.0) * (left if hour == now_hour else 1)
        if hour in charge_hours:
            path.append(SocPathHour(hour, before, before, kwh))
            continue
        expected -= kwh * battery_factor / battery_size * 100
        if hour in floors:
            expected = min(expected, floors[hour])
        elif hour in holds:
            # Held at the floor -- but a battery already below it doesn't
            # rise by itself.
            expected = max(expected, min(before, holds[hour]))
        path.append(SocPathHour(hour, before, expected, kwh))
    return path


def charge_hours_needed(target_pct: float, battery_size: float, battery_max_charge: float) -> int:
    """The whole hours a grid charge of target_pct points takes -- from
    empty, as Node-RED does, unless the caller passes the points missing
    (issue #166, hours_needed() in calculate_battery_charge_decision()).
    The charge stops at the target, and #22 extends it into unplanned
    hours when it falls short."""
    charge_kwh = (battery_size * target_pct) / 100
    return math.ceil((charge_kwh * 1000) / battery_max_charge * _CHARGETIME_SAFETY_MARGIN)


def charge_room_pct(hours: float, battery_size: float, battery_max_charge: float) -> float:
    """charge_hours_needed() the other way (issue #232): the points a grid
    charge of this many whole charge hours gives."""
    return hours * battery_max_charge / 1000 / _CHARGETIME_SAFETY_MARGIN / battery_size * 100


def day_hours_left(status: str, attributes: dict[str, Any], now: Any) -> bool:
    """Issue #223: today's own plan still has a charge hour to run (the
    current one counts) before _DAY_END_HOUR."""
    return status == _STATUS_YES_TODAY and any(
        attributes.get(f"hour_{hour}") is True for hour in range(now.hour, _DAY_END_HOUR)
    )


def manual_night(
    status: str, attributes: dict[str, Any], now: Any, tomorrow_prices_out: bool
) -> str | None:
    """Issue #105: the night (YYYY-MM-DD, the date it ends) a manual charge
    target set now applies to, or None when there is no night plan to
    change: the night that is running (before _NIGHT_END_HOUR, while its
    plan stands or was set manually), else the coming one once tomorrow's
    prices are out -- not today's own "yes_today" before 14:00, which is
    the day plan after the night (as #75), nor while that plan still has
    charge hours left (issue #223)."""
    today = now.date().isoformat()
    if now.hour < _NIGHT_END_HOUR and (
        status == _STATUS_YES_TODAY or attributes.get("manual_night") == today
    ):
        return today
    if tomorrow_prices_out and not day_hours_left(status, attributes, now) and (
        status != _STATUS_YES_TODAY or (now.hour, now.minute) >= _PRICE_CHANGE_KEEP_TODAY_UNTIL
    ):
        return (now + timedelta(days=1)).date().isoformat()
    return None


def carry_to_today(status: str, attributes: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The plan as local midnight leaves it (see _handle_midnight()):
    "yes_tomorrow" becomes "yes_today" with the hour flags and
    _CARRIED_TO_TODAY; "no_price"/"no_surplus"/"no_deferred" and issue
    #105's "no_manual" go back to "not_calculated" (the last keeps the
    manual attributes for the battery card); anything else is unchanged."""
    cleared: dict[str, Any] = {key: None for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES}
    if status == _STATUS_YES_TOMORROW:
        cleared.update(
            {
                key: value
                for key, value in attributes.items()
                if key.startswith("hour_") or key in _CARRIED_TO_TODAY
            }
        )
        return _STATUS_YES_TODAY, cleared
    if status in ("no_price", "no_surplus", _STATUS_DEFERRED, _STATUS_MANUAL_NO):
        if status == _STATUS_MANUAL_NO:
            cleared.update({key: attributes.get(key) for key in _MANUAL_ATTRIBUTES})
        return _STATUS_NOT_CALCULATED, cleared
    return status, dict(attributes)


def missed_midnights(plan_date: str | None, today: date) -> int:
    """Issue #246: how many local midnights passed since plan_date
    (YYYY-MM-DD, the day the restored plan was current on). 0 when it isn't
    known, or when it is ahead of today (the clock isn't set yet)."""
    if plan_date is None:
        return 0
    try:
        return max((today - date.fromisoformat(plan_date)).days, 0)
    except ValueError:
        return 0


def sun_sale_hours(status: str | None, attributes: dict[str, Any]) -> list[int]:
    """Issue #197: the hours tomorrow the plan sells the sun straight to the
    grid (#174), also when it needs no grid charge. A "yes_today" still
    standing is the day that ends now, not tomorrow."""
    if status == _STATUS_YES_TODAY or not attributes.get("pv_direct_kwh"):
        return []
    return list(attributes.get("pv_direct_hours") or [])


def auto_sale(attributes: dict[str, Any]) -> dict[str, Any]:
    """Issue #160: the automation's sale (auto_sale_* attributes) from its
    plan's attributes -- a plan that is itself manual carries them on."""
    if attributes.get("manual_target") is not None:
        return {
            "auto_sale_hours": attributes.get("auto_sale_hours") or [],
            "auto_sale_kwh": attributes.get("auto_sale_kwh") or 0.0,
            "auto_sale_profit": attributes.get("auto_sale_profit") or 0.0,
        }
    return {
        "auto_sale_hours": attributes.get("sale_hours") or [],
        "auto_sale_kwh": attributes.get("sale_kwh") or 0.0,
        "auto_sale_profit": attributes.get("sale_profit") or 0.0,
    }


def auto_charge_target(status: str, attributes: dict[str, Any]) -> float:
    """Issue #105: what the automation's plan charges to tonight (%), 0
    when it doesn't charge."""
    if status not in (_STATUS_YES_TODAY, _STATUS_YES_TOMORROW):
        return 0.0
    try:
        return float(attributes.get("charge_target") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def tonight_hours(
    prices_today: dict[int, float],
    from_hour: int,
    needed: int,
    shares: dict[int, float] | None = None,
) -> list[int]:
    """Issue #105: the cheapest of the running night's hours from
    from_hour, as many as the charge needs (at least one, at most what is
    left of the night)."""
    night = sorted(
        ((hour, price) for hour, price in prices_today.items() if from_hour <= hour < _NIGHT_END_HOUR),
        key=lambda item: item[1],
    )
    return sorted(hour for hour, _price in pick_hours(night, max(needed, 1), shares))


def calculate_battery_charge_decision(
    inputs: BatteryChargeInputs,
) -> tuple[str, dict[str, Any]]:
    """One run of Node-RED's "Skal batteri lades". Returns (status,
    attributes). Pure -- testable on its own. Caller (_run() below) is
    responsible for not calling this at all when tomorrow's prices aren't
    available yet -- Node-RED throws and produces no output in that case,
    which here means: don't touch the sensor, keep showing the last run's
    value.
    """
    battery_max_charge = effective_max_charge(inputs.battery_max_charge_raw)
    manual = inputs.manual_target is not None
    # DIFF (Claus 2026-11-20): 100 % before a dark day, else 95 %.
    ceiling = night_charge_ceiling(inputs.expected_solar_tomorrow_8_16, inputs.day_consumption)

    price_tomorrow_day = [(h, inputs.prices_tomorrow[h]) for h in range(0, _DAY_END_HOUR)]
    price_tomorrow_evening = [
        (h, inputs.prices_tomorrow[h]) for h in range(_DAY_END_HOUR, 24)
    ]

    battery_kwh = (inputs.battery_size * inputs.battery_target) / 100

    # Issue #43: cautious PV surplus tomorrow, and the part of target it
    # leaves for tonight's grid charge.
    pv_forecast = cautious_pv_forecast(inputs.expected_solar_tomorrow_8_16)
    expected_surplus = (
        pv_forecast - inputs.day_consumption
        if pv_forecast is not None and inputs.day_consumption is not None
        else None
    )
    def hours_needed(target_pct: float) -> int:
        """Issue #166: counted from the expected SoC at midnight, plus
        _PLAN_RESERVE_HOURS -- from empty (Node-RED) while it is unknown.
        So the cheapest hours are planned, and the ones the battery doesn't
        need are left to the sale (#64), priced at the hours really
        charged."""
        if inputs.start_soc is None:
            return charge_hours_needed(target_pct, inputs.battery_size, battery_max_charge)
        missing = target_pct - inputs.start_soc
        if missing <= 0:
            return 0
        return charge_hours_needed(missing, inputs.battery_size, battery_max_charge) + _PLAN_RESERVE_HOURS

    prices_sorted_day = sorted(price_tomorrow_day, key=lambda item: item[1])
    prices_sorted_evening = sorted(price_tomorrow_evening, key=lambda item: item[1], reverse=True)
    shares = inputs.charge_shares

    def cheapest_for(hours: int) -> list[tuple[int, float]]:
        """The cheapest hours worth `hours` whole charge hours -- more of
        them when a car takes a part of the fuse (issue #198)."""
        return pick_hours(prices_sorted_day, hours, shares)

    def with_share(hours: list[tuple[int, float]]) -> list[tuple[float, float]]:
        return [(price, share_of(shares, hour)) for hour, price in hours]

    # Issue #174: the PV surplus in hours that sell dearer than tonight's
    # charge (the hours a charge to _SALE_CHARGE_CEILING takes) plus the
    # sale threshold is sold straight to the grid -- the battery keeps room
    # only for the rest (kept_surplus), and the room the direct PV would have
    # filled is charged from the grid below. Only while selling is on
    # (Claus 2026-12-03): with it off, no grid energy is bought to sell PV.
    direct_price = None
    if inputs.billing_method != BILLING_METHOD_FIXED_PRICE and inputs.sale_price_difference > 0:
        direct_margin = inputs.sale_price_difference
        direct_charge_hours = max(hours_needed(_SALE_CHARGE_CEILING), 1)
        direct_price = round(
            average_price(with_share(cheapest_for(direct_charge_hours))) + direct_margin, 2
        )
    direct_pv = direct_sale_pv(
        expected_surplus,
        inputs.day_hourly_consumption,
        inputs.pv_hourly_tomorrow,
        inputs.sale_prices_tomorrow,
        direct_price,
    )
    kept_surplus = direct_pv.reserved

    # Issue #141: charge full -- with room for tomorrow's PV surplus -- when
    # it is cheap enough; applied below when it is above the plan's target.
    full_soc = full_charge_soc(kept_surplus, inputs.battery_size, inputs.battery_min_soc)
    full_price = (
        full_charge_price(
            inputs.always_charge_price,
            with_share(cheapest_for(hours_needed(full_soc))),
        )
        if full_soc is not None and not manual and inputs.billing_method != BILLING_METHOD_FIXED_PRICE
        else None
    )

    # The charge hours the full target would need (#43) -- their average is
    # the charge price issue #50's break-even is based on (see module
    # docstring).
    full_charge_target = partial_charge_target(
        inputs.battery_target, inputs.battery_size, kept_surplus, inputs.battery_min_soc
    )
    full_hours = hours_needed(full_charge_target)

    # Issue #166: "no charge needed" stays Node-RED's (a target of 0) -- a
    # battery already above the target still plans its sale and the card.
    if charge_hours_needed(full_charge_target, inputs.battery_size, battery_max_charge) <= 0 and not manual and not (
        full_price is not None and full_soc is not None and full_soc > inputs.battery_min_soc
    ):
        attributes: dict[str, Any] = {
            key: None for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
            if not key.startswith("hour_")
        }
        for hour in range(24):
            attributes[f"hour_{hour}"] = False
        return "no_charge_needed", attributes

    avg_charge_price = average_price(with_share(cheapest_for(max(full_hours, 1))))
    evening_hourly = evening_hour_consumption(inputs)
    break_even, worth_hours, covered_hours, covered_kwh = worth_charging(
        inputs.prices_tomorrow,
        avg_charge_price,
        inputs.price_difference_threshold,
        evening_hourly,
    )
    # Issue #59: the daytime hours worth it -- a charge for them alone still
    # covers 17-21 (see module docstring).
    day_hours, day_kwh = worth_day_hours(
        inputs.prices_tomorrow,
        break_even,
        inputs.day_hourly_consumption,
        inputs.pv_hourly_tomorrow,
    )
    if day_hours and not covered_hours:
        covered_hours = list(_EVENING_HOURS)
        covered_kwh = sum(evening_hourly[hour] for hour in covered_hours)
    # Issue #104/#181: only what the battery holds up to the ceiling, in the
    # dearest of the daytime and evening hours -- see the module docstring.
    day_needs = day_hour_needs(inputs.day_hourly_consumption, inputs.pv_hourly_tomorrow)
    if day_hours or covered_hours:
        fitted = fit_battery_hours(
            day_hours,
            covered_hours,
            inputs.prices_tomorrow,
            day_needs,
            evening_hourly,
            max(ceiling - inputs.battery_min_soc, 0.0) / 100 * inputs.battery_size / inputs.battery_factor,
            avg_charge_price * inputs.battery_factor,
        )
        day_hours, day_kwh = fitted.day_hours, fitted.day_kwh
        covered_hours, covered_kwh = fitted.evening_hours, fitted.evening_kwh
    # Issue #50: tonight's grid charge only covers the hours worth it (and
    # always 17-21 -- issue #181: as far as the battery holds them after
    # dearer daytime hours) -- issue #59: plus the daytime hours worth it,
    # on top of the evening, which stays the floor during the day --
    # then #43 takes tomorrow's expected PV surplus off.
    evening_reserve = min(
        inputs.battery_target,
        inputs.battery_min_soc + math.ceil(covered_kwh * inputs.battery_factor / inputs.battery_size * 100),
    )

    def day_points(kwh: float) -> int:
        return math.ceil(kwh * inputs.battery_factor / inputs.battery_size * 100) if kwh > 0 else 0

    day_pct = day_points(day_kwh)
    # Issue #214: one evening hour more, for an evening above the average.
    evening_extra = evening_extra_soc(
        inputs.prices_tomorrow,
        avg_charge_price,
        covered_hours,
        evening_hourly,
        inputs.battery_size,
        inputs.battery_factor,
        min(ceiling - day_pct, inputs.battery_target) - evening_reserve,
    )
    evening_reserve += evening_extra
    # Issue #243: last, so a lone hour only gets room nothing else uses.
    for hour in lone_hours(
        day_hours, covered_hours, inputs.prices_tomorrow, break_even, day_needs
    ):
        with_hour = day_kwh + day_needs[hour]
        if evening_reserve + day_points(with_hour) <= ceiling:
            day_hours = sorted([*day_hours, hour])
            day_kwh, day_pct = with_hour, day_points(with_hour)
    worth_target = min(max(ceiling, evening_reserve), evening_reserve + day_pct)
    charge_target = partial_charge_target(
        worth_target, inputs.battery_size, kept_surplus, inputs.battery_min_soc
    )
    # Issue #70: the PV surplus refills what #43 took off the charge before
    # the evening -- so the daytime hours may use it (day_floors() below).
    pv_refill = worth_target - charge_target
    # Issue #163: the room tomorrow's PV surplus fills is not charged from
    # the grid for a sale -- that pushed the PV out to the grid at a cheap
    # midday price (Rene 2026-12-02: 100 % for a sale with 9.8 kWh surplus).
    # Issue #174: only the room the kept PV fills -- the direct PV sells for
    # more than the charge costs.
    pv_room = (
        max(kept_surplus, 0.0) / inputs.battery_size * 100
        if kept_surplus is not None and inputs.battery_size > 0
        else 0.0
    )

    # Issue #64: the room left above the house's own plan, filled for
    # selling -- see the module docstring.
    sale_hours: list[int] = []
    sale_kwh = 0.0
    sale_pv_kwh = 0.0
    sale_profit = 0.0
    floors: list[int] = []
    if (
        inputs.sale_price_difference > 0
        and inputs.sale_prices_tomorrow
        and len(inputs.sale_prices_tomorrow) == 24
        and inputs.battery_size > 0
    ):
        house_target = charge_target
        house_kwh = dict(day_hour_needs(inputs.day_hourly_consumption, inputs.pv_hourly_tomorrow))
        house_kwh.update(evening_hourly)
        base_hours = max(hours_needed(house_target), 0)
        # The extra charge hours after the house's own, cheapest first --
        # each charges what hours_needed() counts on per hour. Issue #159:
        # today's remaining hours count too -- move_to_today() below moves
        # the planned hours to them when they are cheaper.
        charge_pool = sorted(
            [item for item in with_share(prices_sorted_day) if item[1] >= MIN_SHARE]
            + [(price, 1.0) for price in (inputs.prices_today_remaining or {}).values()],
            key=lambda item: item[0],
        )
        base_count = 0
        base_got = 0.0
        while base_count < len(charge_pool) and base_got < base_hours - 1e-9:
            base_got += charge_pool[base_count][1]
            base_count += 1
        extra = charge_pool[base_count:]
        kwh_per_charge_hour = battery_max_charge / 1000 / _CHARGETIME_SAFETY_MARGIN / inputs.battery_factor
        # Issue #186: what a kWh sold to the grid costs in SoC -- the
        # house's battery_factor is a calibration for its consumption only.
        sale_factor = inputs.battery_sale_factor or inputs.battery_factor
        sale_ceiling = max(ceiling, _SALE_CHARGE_CEILING)
        room_kwh = max(sale_ceiling - house_target - pv_room, 0.0) / 100 * inputs.battery_size / sale_factor
        max_power_kw = (
            inputs.battery_max_charge_raw
            if inputs.battery_max_charge_raw is not None
            else _BATTERY_MAX_CHARGE_FALLBACK
        ) / 1000
        covered_later = sorted(set(day_hours) | set(covered_hours))
        candidates = list(_SALE_HOURS)
        # Issue #163: the PV beyond the house's plan -- after the points it
        # refills for the house and what the evening hours the charge does
        # not cover will take from it.
        uncovered = [hour for hour in evening_hourly if hour not in covered_hours]
        uncovered_pct = (
            sum(evening_hourly[hour] for hour in uncovered) * inputs.battery_factor / inputs.battery_size * 100
        )
        pv_sale = pv_for_sale(
            kept_surplus,
            pv_refill + uncovered_pct,
            inputs.day_hourly_consumption,
            direct_pv.pv_kept,
            inputs.sale_prices_tomorrow,
            inputs.battery_size,
            sale_factor,
        )

        def sale_target(grid_kwh: float) -> float:
            """The night charge target with grid_kwh charged for the sale
            -- only the grid's part is charged tonight."""
            sale_pct = math.ceil(grid_kwh * sale_factor / inputs.battery_size * 100) if grid_kwh > 0 else 0
            return min(sale_ceiling, house_target + sale_pct)

        def last_charge_hour(grid_kwh: float) -> int:
            """Issue #182: the last of tomorrow's hours the charge for
            grid_kwh runs in -- after #75/#159 moved the hours today's
            remaining ones gain by (move_to_today(), as below), since
            today's hours all come before the sale; -1 when all moved."""
            hours = cheapest_for(max(hours_needed(sale_target(grid_kwh)), 1))
            kept, _today, _moved = move_to_today(
                hours,
                inputs.prices_today_remaining or {},
                charge_hour_cost(inputs, battery_max_charge, average_price(with_share(hours))),
            )
            return max((hour for hour, _price in kept), default=-1)

        def plan_count(
            count: int, hours: list[int]
        ) -> tuple[list[int], float, float, dict[int, float], float]:
            """plan_sale() with `count` extra charge hours, hours that sell
            only a little left out (issue #175)."""
            while True:
                result = plan_sale(
                    inputs.sale_prices_tomorrow,
                    average_price(extra[:count]),
                    inputs.sale_price_difference,
                    max_power_kw,
                    house_kwh,
                    min(room_kwh, sum(share for _price, share in extra[:count]) * kwh_per_charge_hour),
                    hours,
                    pv_sale,
                )
                small = {hour for hour, energy in result[3].items() if energy < _SALE_MIN_HOUR_KWH}
                if not small:
                    return result
                hours = [hour for hour in hours if hour not in small]

        def best_sale(
            hours_allowed: list[int],
        ) -> tuple[list[int], float, float, dict[int, float], float]:
            """The most profitable number of extra charge hours: each one
            more adds energy, but at its own (higher) price. The battery
            must be charged before it can sell -- issue #182 (Rene
            2026-12-07): checked for each count, so a sale the night's
            hours charge for in time isn't dropped because a bigger one
            needs a daytime charge hour after the sale (no sale at 07-09 at
            4.4-5.2 kr: the 7th charge hour was 13:00)."""
            best: tuple[list[int], float, float, dict[int, float], float] = ([], 0.0, 0.0, {}, 0.0)
            for count in range(1, len(extra) + 1):
                hours = list(hours_allowed)
                for _attempt in range(3):
                    result = plan_count(count, hours)
                    last = last_charge_hour(result[4])
                    if not result[0] or min(result[0]) > last:
                        break
                    # Only the hours after the charge -- planned again,
                    # since a smaller sale may need fewer charge hours.
                    hours = [hour for hour in hours if hour > last]
                else:
                    continue
                if result[0] and min(result[0]) > last and result[2] > best[2]:
                    best = result
            return best

        sale_hours, sale_kwh, sale_profit, sold, grid_kwh = best_sale(candidates)
        if grid_kwh <= 0.05 or sale_profit < _SALE_MIN_PROFIT:
            # Issue #163: the PV is only sold along with a sale charged
            # from the grid -- a PV-only sale is issue #65. Issue #175:
            # nor is a sale too small to be worth its commands.
            sale_hours, sale_kwh, sale_profit, sold, grid_kwh = [], 0.0, 0.0, {}, 0.0
        sale_pv_kwh = sale_kwh - grid_kwh
        charge_target = sale_target(grid_kwh)
        if sale_pv_kwh > 0:
            # Issue #163: the evening hours the PV was kept for are held too.
            covered_later = sorted(set(covered_later) | set(uncovered))
        floors = sale_floors(
            sale_hours,
            house_kwh,
            covered_later,
            inputs.battery_min_soc,
            inputs.battery_size,
            sold,
            inputs.battery_factor,
            sale_factor,
            evening_extra,
        )

    # Issue #174: the room the direct PV would otherwise fill -- above the
    # plan and the room the kept PV fills -- is charged from the grid, so the
    # battery is full when the dear hours' PV comes and it goes to the grid.
    # Not for the user's own target (#105), which is applied below.
    direct_fill = 0.0
    if direct_pv.direct > 0.05 and inputs.battery_size > 0 and not manual:
        kept_pct = max(kept_surplus or 0.0, 0.0) / inputs.battery_size * 100
        direct_fill = float(
            math.ceil(
                min(
                    direct_pv.direct / inputs.battery_size * 100,
                    max(_SALE_CHARGE_CEILING - charge_target - kept_pct, 0.0),
                )
            )
        )
        charge_target = min(float(_SALE_CHARGE_CEILING), charge_target + direct_fill)

    # Rounded up after the sale floors are set, so the extra
    # 1-2 % is only kept in the battery, never planned to be used.
    if ceiling - _ROUND_UP_TO_CEILING_POINTS <= charge_target < ceiling:
        charge_target = ceiling

    # Issue #141: cheap enough, and the room for tomorrow's PV surplus is
    # above the planned target -- charge to it, on top of whatever the plan
    # above wanted (the sale stays within it).
    full_charge = full_price is not None and full_soc is not None and full_soc > charge_target
    if full_charge:
        charge_target = float(full_soc)

    # Issue #105: the user's own target for this night -- and no sale, which
    # would sell what the user chose to keep (see the module docstring).
    if manual:
        charge_target = min(_MANUAL_CHARGE_CEILING, float(inputs.manual_target))
        sale_hours, sale_kwh, sale_profit, floors, sale_pv_kwh = [], 0.0, 0.0, [], 0.0

    # Issue #163: the PV only refills what fits above the final target (a
    # full charge, a sale or the user's own target leave less room for it).
    pv_refill = min(pv_refill, max(_FULL_CHARGE_TARGET - charge_target, 0.0))
    hour_floors = day_floors(
        day_hours,
        evening_reserve,
        pv_refill,
        inputs.day_hourly_consumption,
        direct_pv.pv_kept,
        inputs.battery_min_soc,
    )
    day_floor = min(hour_floors) if hour_floors else max(inputs.battery_min_soc, evening_reserve - pv_refill)

    cheapest_hours = cheapest_for(max(hours_needed(charge_target), 1))
    most_expensive_hours = prices_sorted_evening[:_NUM_MOST_EXPENSIVE_HOURS]

    avg_cheapest_hours = round(average_price(with_share(cheapest_hours)), 2)
    avg_most_expensive_hours = round(
        _average([price for _hour, price in most_expensive_hours]), 2
    )
    price_difference = round(avg_most_expensive_hours - avg_cheapest_hours, 2)

    # Issue #75: only a plan that will charge moves hours -- the status is
    # decided below, so this is applied once it is known.
    kept_hours, today_hours, moved_from = move_to_today(
        cheapest_hours,
        inputs.prices_today_remaining or {},
        charge_hour_cost(inputs, battery_max_charge, avg_cheapest_hours),
    )

    cheapest_hour_set = {hour for hour, _price in cheapest_hours}
    attributes = {
        "avg_cheapest_hours": avg_cheapest_hours,
        "avg_most_expensive_hours": avg_most_expensive_hours,
        "price_difference": price_difference,
        "charge_target": charge_target,
        "charge_ceiling": ceiling,
        "full_charge": full_charge,
        "full_charge_soc": full_soc if full_charge else None,
        "full_charge_price": full_price if full_charge else None,
        "expected_pv_surplus": None if kept_surplus is None else round(kept_surplus, 2),
        "pv_direct_kwh": round(direct_pv.direct, 2),
        "pv_direct_hours": direct_pv.direct_hours,
        "pv_direct_price": direct_pv.price,
        "pv_direct_fill": direct_fill,
        "break_even_price": break_even,
        "worth_hours": worth_hours,
        "covered_hours": covered_hours,
        "covered_kwh": round(covered_kwh, 2),
        "evening_extra_soc": evening_extra,
        "day_hours": day_hours,
        "day_kwh": round(day_kwh, 2),
        "evening_reserve_soc": evening_reserve if day_hours else None,
        "day_floor_soc": day_floor if day_hours else None,
        "day_floors": hour_floors if day_hours else [],
        "sale_hours": sale_hours,
        "sale_floors": floors,
        "sale_kwh": round(sale_kwh, 2),
        "sale_pv_kwh": round(sale_pv_kwh, 2),
        "sale_profit": round(sale_profit, 2),
        "start_soc": None if inputs.start_soc is None else round(inputs.start_soc),
        "charge_hour_shares": {str(hour): share for hour, share in shares.items()} if shares else None,
    }
    for hour in range(24):
        attributes[f"hour_{hour}"] = hour in cheapest_hour_set

    if manual:
        # Issue #105: the user's choice wins over every reason not to charge
        # (and over a postponement).
        status = _STATUS_YES_TOMORROW if charge_target > inputs.battery_min_soc else _STATUS_MANUAL_NO
        if status == _STATUS_MANUAL_NO:
            for hour in range(24):
                attributes[f"hour_{hour}"] = False
    elif inputs.billing_method == BILLING_METHOD_FIXED_PRICE:
        status = "no_price"
    elif inputs.previous_status == _STATUS_DEFERRED:
        status = _STATUS_DEFERRED
    elif full_charge:
        # Issue #141: the user's price wins over "not worth it".
        status = "yes_tomorrow"
    elif not worth_hours and not day_hours and not sale_hours and direct_fill <= 0:
        # Issue #50: no evening hour pays for the charge -- issue #59: and
        # no daytime hour either -- issue #64: and no sale.
        status = "no_price"
    elif direct_fill > 0:
        # Issue #174: the room the direct PV would have filled is charged.
        status = "yes_tomorrow"
    elif not sale_hours and kept_surplus is not None and kept_surplus >= min(
        battery_kwh, (covered_kwh + day_kwh) * inputs.battery_factor
    ):
        # Issue #43: the cautious surplus (Node-RED: the normal forecast)
        # -- issue #50: enough when it covers the hours worth charging for.
        status = "no_surplus"
    else:
        status = "yes_tomorrow"

    attributes["today_charge_hours"] = []
    attributes["today_charge_date"] = None
    attributes["moved_from_hours"] = []
    attributes["today_charge_pct"] = None
    if status == "yes_tomorrow" and today_hours and inputs.battery_size > 0:
        # The SoC one planned hour charges -- hours_needed() backwards.
        # Issue #159: tonight's hours charge towards charge_target instead.
        day_moved = [hour for hour, _price in today_hours if hour < _DAY_END_HOUR]
        pct_per_hour = battery_max_charge / 1000 / _CHARGETIME_SAFETY_MARGIN / inputs.battery_size * 100
        attributes["today_charge_pct"] = math.ceil(
            min(len(day_moved) * pct_per_hour, max(charge_target - inputs.battery_min_soc, 0.0))
        ) if day_moved else None
        kept_set = {hour for hour, _price in kept_hours}
        attributes["today_charge_hours"] = sorted(hour for hour, _price in today_hours)
        attributes["today_charge_date"] = inputs.today
        attributes["moved_from_hours"] = sorted(moved_from)
        for hour in range(24):
            attributes[f"hour_{hour}"] = hour in kept_set
        attributes["avg_cheapest_hours"] = round(
            average_price(with_share(kept_hours) + [(price, 1.0) for _hour, price in today_hours]), 2
        )
        attributes["price_difference"] = round(
            avg_most_expensive_hours - attributes["avg_cheapest_hours"], 2
        )

    return status, attributes


def plan_with_today_charge(
    inputs: BatteryChargeInputs,
    start_soc_for: Callable[[frozenset[int]], float | None],
) -> tuple[str, dict[str, Any]]:
    """Issue #166 (Claus 2026-12-03): calculate_battery_charge_decision()
    with start_soc counted without today's own charge hours -- which only
    the plan itself chooses. Planned again with the hours the last plan
    chose (start_soc_for(hours) -> the SoC expected at midnight) until it
    charges in exactly the hours it counted on; a plan that leaves one of
    them out counted on a charge that won't come, so the first plan --
    which counted on none -- is used then."""
    counted: frozenset[int] = frozenset()
    first: tuple[str, dict[str, Any]] | None = None
    for _attempt in range(_TODAY_CHARGE_PASSES):
        result = calculate_battery_charge_decision(replace(inputs, start_soc=start_soc_for(counted)))
        if first is None:
            first = result
        chosen = frozenset(result[1].get("today_charge_hours") or [])
        if chosen == counted:
            return result
        if not counted <= chosen:
            break
        counted = chosen
    return first  # type: ignore[return-value]


@dataclass(frozen=True)
class KeptSale:
    """Issue #183: what one of today's sale hours no longer sells."""

    hour: int
    kwh: float  # kWh kept in the battery instead of sold
    sale_price: float  # what the hour sells for (kr/kWh)
    charge_price: float  # the night charge it replaces (kr/kWh, average)


@dataclass(frozen=True)
class SaleRevision:
    """Issue #183: today's sale after revise_today_sale()."""

    floors: dict[int, float]  # today's sale hours left -> the SoC (%) each stops at
    kept: list[KeptSale]


def night_charge_chunks(
    attributes: dict[str, Any],
    prices_tomorrow: list[float],
    prices_today_remaining: dict[int, float] | None,
    battery_size: float,
    battery_factor: float,
    battery_max_charge: float,
    sale_factor: float | None = None,
    shares: dict[int, float] | None = None,
) -> list[tuple[float, float]]:
    """Issue #183: the grid charge a plan buys, as (price kr/kWh, kWh of a
    sale it stands for), dearest first -- what energy kept from today's sale
    saves first. The plan's own units (sale_target(), kwh_per_charge_hour):
    the charge from start_soc to charge_target, in its cheapest planned
    hours (tomorrow's, and today's own from #75/#159) -- each charges at
    most one hour's worth, and the dearest one the rest, since the charge
    stops at the target and cheaper_hours_suffice() skips a dearer hour.
    Issue #186: the charge counted in kWh of a sale at sale_factor (None =
    battery_factor), as sale_target() does; an hour's worth as the plan."""
    target = attributes.get("charge_target")
    start = attributes.get("start_soc")
    if target is None or start is None or battery_size <= 0 or battery_factor <= 0:
        return []
    need = max(float(target) - float(start), 0.0) / 100 * battery_size / (sale_factor or battery_factor)
    today = prices_today_remaining or {}
    prices = [
        (prices_tomorrow[hour], share_of(shares, hour)) for hour in range(24) if attributes.get(f"hour_{hour}")
    ]
    prices += [(today[hour], 1.0) for hour in attributes.get("today_charge_hours") or [] if hour in today]
    per_hour = battery_max_charge / 1000 / _CHARGETIME_SAFETY_MARGIN / battery_factor
    chunks: list[tuple[float, float]] = []
    for price, share in sorted(prices):
        if need <= 0.005:
            break
        energy = min(per_hour * share, need)
        chunks.append((price, energy))
        need -= energy
    return sorted(chunks, key=lambda chunk: -chunk[0])


def revise_today_sale(
    sale_floors: dict[int, float],
    now_hour: int,
    path: list[SocPathHour],
    sale_prices: dict[int, float],
    chunks: list[tuple[float, float]],
    threshold: float,
    battery_size: float,
    battery_factor: float,
    sale_factor: float | None = None,
) -> SaleRevision | None:
    """Issue #183 (Claus 2026-12-08): today's sale planned last night was
    priced against last night's charge -- once tomorrow's prices are out,
    selling now is weighed against keeping the energy instead. What was
    charged for it is paid either way; a kWh kept saves the night charge
    it replaces (chunks, dearest first, night_charge_chunks()). So the
    cheapest sale hours first, a kWh is kept while its sale price minus
    that charge price / (1 - _SALE_CHARGE_LOSS) -- the plan's own sum
    (plan_sale()) -- is below the sale threshold: a sale costs one cycle
    more than keeping the energy. What the night charge doesn't need is
    sold as planned. An hour that would sell under _SALE_MIN_HOUR_KWH, or a
    sale earning under _SALE_MIN_PROFIT in all, is dropped (#175). Only the
    hours that haven't started; the hours after a kept kWh stop that much
    higher. Issue #186: the house's share of an hour at battery_factor, the
    sold kWh at sale_factor (None = battery_factor). None when nothing
    changes or something is unknown."""
    future = sorted(hour for hour in sale_floors if hour > now_hour)
    sale_factor = sale_factor or battery_factor
    if not future or not chunks or battery_size <= 0 or battery_factor <= 0 or sale_factor <= 0:
        return None
    by_hour = {entry.hour: entry for entry in path}
    sold: dict[int, float] = {}
    for hour in future:
        entry = by_hour.get(hour)
        if entry is None or hour not in sale_prices:
            return None
        drop_kwh = (entry.soc_start - entry.soc_end) / 100 * battery_size
        sold[hour] = max((drop_kwh - entry.house_kwh * battery_factor) / sale_factor, 0.0)

    loss = 1 - _SALE_CHARGE_LOSS
    left = [[price, energy] for price, energy in chunks]
    kept: dict[int, float] = {hour: 0.0 for hour in future}
    kept_cost: dict[int, float] = {hour: 0.0 for hour in future}
    profit = 0.0
    index = 0
    # The cheapest sale against the dearest charge first -- once a pair
    # passes, every later one does too (dearer sale, cheaper charge).
    for hour in sorted(future, key=lambda h: (sale_prices[h], -h)):
        energy = sold[hour]
        while energy > 0.005:
            if index >= len(left):
                profit += energy * threshold  # nothing to replace: sold as planned
                break
            price, chunk = left[index]
            take = min(energy, chunk)
            margin = sale_prices[hour] - price / loss
            if margin < threshold:
                kept[hour] += take
                kept_cost[hour] += take * price
            else:
                profit += take * margin
            energy -= take
            left[index][1] -= take
            if left[index][1] <= 0.005:
                index += 1
    if not any(kwh > 0.005 for kwh in kept.values()):
        return None
    for hour in future:
        if 0.005 < kept[hour] and sold[hour] - kept[hour] < _SALE_MIN_HOUR_KWH:
            kept[hour] = sold[hour]
    if profit < _SALE_MIN_PROFIT:
        kept = dict(sold)

    floors = {hour: floor for hour, floor in sale_floors.items() if hour <= now_hour}
    raised = 0.0
    for hour in future:
        raised += kept[hour] * sale_factor / battery_size * 100
        if sold[hour] - kept[hour] > 0.005:
            floors[hour] = float(min(_FULL_CHARGE_TARGET, math.ceil(sale_floors[hour] + raised - 1e-9)))
    return SaleRevision(
        floors=floors,
        kept=[
            KeptSale(
                hour=hour,
                kwh=round(kept[hour], 2),
                sale_price=round(sale_prices[hour], 2),
                charge_price=round(kept_cost[hour] / kept[hour], 2) if kept_cost[hour] > 0 else 0.0,
            )
            for hour in future
            if kept[hour] > 0.005
        ],
    )


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


@dataclass
class PwMngtBatteryChargeDecisionStoredData(restore_state.ExtraStoredData):
    """What PwMngtBatteryChargeDecisionSensor restores across a restart:
    just enough to show a sensible value until the next run, same idea as
    other _data.py modules' restore handling."""

    status: str | None
    attributes: dict[str, Any]
    # Issue #105: {"target", "night"} and the automation's plan for that
    # night ({"night", "status", "attributes"}) -- see the module docstring.
    manual: dict[str, Any] | None = None
    auto_plan: dict[str, Any] | None = None
    # Issue #139: {"date", "end", "soc"} -- see _record_plan_end().
    plan_end: dict[str, Any] | None = None
    # Issue #246: the day (YYYY-MM-DD) the status is as of.
    plan_date: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "attributes": self.attributes,
            "manual": self.manual,
            "auto_plan": self.auto_plan,
            "plan_end": self.plan_end,
            "plan_date": self.plan_date,
        }

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> "PwMngtBatteryChargeDecisionStoredData":
        return cls(
            status=restored.get("status"),
            attributes=dict(restored.get("attributes") or {}),
            manual=restored.get("manual"),
            auto_plan=restored.get("auto_plan"),
            plan_end=restored.get("plan_end"),
            plan_date=restored.get("plan_date"),
        )


class PwMngtBatteryChargeDecisionSensor(restore_state.RestoreEntity, SensorEntity):
    """The PV device's battery_charge_status sensor. See the module
    docstring for what triggers a run."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = "not_calculated"
        self._attr_extra_state_attributes = {
            key: None for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
        }
        self._entry = entry
        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._forecast_tomorrow_entity_id = entity_map.get(ENTITY_KEY_PV_FORECAST_TOMORROW) or None
        self._pending_hourly_recheck: Any = None
        self._pending_price_change: Any = None
        self._pending_car_replan: Any = None
        self._car_battery_used = False  # issue #200
        self._tomorrow_entity_id: str | None = None
        # Issue #158: the last run planned without tomorrow's sale prices.
        self._planned_without_sale_prices = False
        # Issue #105 -- see PwMngtBatteryChargeDecisionStoredData.
        self._manual: dict[str, Any] | None = None
        self._auto_plan: dict[str, Any] | None = None
        # Issue #139: {"date", "end", "soc"} -- the SoC when today's charge
        # plan ended without reaching its target, see _record_plan_end().
        # Kept outside the plan's attributes, which a new run replaces.
        self._plan_end: dict[str, Any] | None = None
        # Issue #246: the day the status is as of -- moved on only by the
        # midnight handling, so a midnight Home Assistant was down for shows
        # as a date in the past at the next start.
        self._plan_date: str = dt_util.now().date().isoformat()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes = dict(self._attr_extra_state_attributes or {})
        plan_end = self._plan_end
        if (
            self._attr_native_value == _STATUS_YES_TODAY
            and plan_end is not None
            and plan_end["date"] == dt_util.now().date().isoformat()
            and plan_end["end"] == self._plan_end_hour()
        ):
            attributes["plan_end_soc"] = plan_end["soc"]
        return attributes

    def _plan_end_hour(self) -> int | None:
        """The hour (1-24) the current plan's charge hours end at -- the
        planned hours plus the ones extended after them (#22). Same rule as
        the battery card's _planEnded()."""
        attributes = self._attr_extra_state_attributes or {}
        hours = [hour for hour in range(24) if attributes.get(f"hour_{hour}") is True]
        hours += [int(hour) for hour in attributes.get("extended_hours") or []]
        return max(hours) + 1 if hours else None

    @callback
    def _record_plan_end(self) -> None:
        """Issue #139: on the hour, keep the SoC once today's plan is over
        but still "yes_today" (its target wasn't reached) -- the battery
        card says what it ended at, not the SoC later in the day, after the
        day plan (#59) has used of it. A night plan counts as over from 06
        (it may be extended until then); a plan ending at 14 is kept at
        14:00. Kept over a restart (extra_restore_state_data)."""
        if self._attr_native_value != _STATUS_YES_TODAY:
            return
        end = self._plan_end_hour()
        now = dt_util.now()
        if end is None or now.hour < max(end, _NIGHT_END_HOUR):
            return
        today = now.date().isoformat()
        if self._plan_end is not None and self._plan_end["date"] == today and self._plan_end["end"] == end:
            return
        entity_id = pv_properties.battery_soc_entity_id(self.hass, self._entry)
        soc = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        if soc is None:
            return
        self._plan_end = {"date": today, "end": end, "soc": round(soc)}
        self.async_write_ha_state()

    @property
    def extra_restore_state_data(self) -> PwMngtBatteryChargeDecisionStoredData:
        return PwMngtBatteryChargeDecisionStoredData(
            status=self._attr_native_value,
            attributes=dict(self._attr_extra_state_attributes),
            manual=self._manual,
            auto_plan=self._auto_plan,
            plan_end=self._plan_end,
            plan_date=self._plan_date,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        restored = await self.async_get_last_extra_data()
        if restored is not None:
            data = PwMngtBatteryChargeDecisionStoredData.from_dict(restored.as_dict())
            if data.status is not None:
                self._attr_native_value = data.status
                self._attr_extra_state_attributes = {
                    key: data.attributes.get(key)
                    for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
                }
            self._manual = data.manual
            self._auto_plan = data.auto_plan
            self._plan_end = data.plan_end
            self._prune_manual()
            await self._async_catch_up_midnight(data.plan_date)

        # Issue #105: the battery card's manual night target.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_manual_charge_target(self._entry.entry_id),
                self._handle_manual_target,
            )
        )

        # Issue #198: a car's night charge was planned, changed or dropped.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_car_hours(self._entry.entry_id), self._handle_car_hours_changed
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_car_battery_ended(self._entry.entry_id), self._handle_car_battery_ended
            )
        )
        self.async_on_remove(self._cancel_car_replan)

        # Issue #52: clear on "manual", decide again on "auto".
        battery_mode_entity_id = pv_properties.battery_mode_entity_id(self.hass, self._entry)
        if battery_mode_entity_id:
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass, [battery_mode_entity_id], self._handle_battery_mode_change
                )
            )

        # Postpone button (button.py) and the local-midnight reset.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_postpone_battery_charge(self._entry.entry_id),
                self._handle_postpone,
            )
        )
        self.async_on_remove(
            event.async_track_time_change(
                self.hass, self._handle_midnight, hour=0, minute=0, second=0
            )
        )
        self.async_on_remove(
            event.async_track_time_change(
                self.hass,
                self._handle_day_end,
                hour=_DAY_END_HOUR_MINUTE[0],
                minute=_DAY_END_HOUR_MINUTE[1],
                second=0,
            )
        )
        # Hourly nudge -- see module docstring. Node-RED: inject "Time",
        # cron "0 0-23 * * *".
        self.async_on_remove(
            event.async_track_time_change(
                self.hass, self._handle_hourly_recheck, minute=0, second=0
            )
        )

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_charge_hour_marked(self._entry.entry_id),
                self._handle_hour_marked,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_charge_watchdog(self._entry.entry_id),
                self._handle_charge_watchdog,
            )
        )

        # data/battery_charge_level.py (the "SOC >= target" gate) -- the
        # charge finished, so stop treating tonight as "still charging".
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_battery_charge_target_reached(self._entry.entry_id),
                self._handle_target_reached,
            )
        )

        tomorrow_entity_id = auto_detect_tomorrow_prices_entity_id(self.hass)
        if not tomorrow_entity_id:
            LOGGER.warning(
                "PwMngt: could not find the Strømligning 'tomorrow prices' "
                "entity (looked for translation_key '%s') -- '%s' will "
                "stay at its last known value",
                _STROMLIGNING_TOMORROW_TRANSLATION_KEY,
                self.entity_description.key,
            )
            return
        self._tomorrow_entity_id = tomorrow_entity_id

        # Issue #75: plan as soon as tomorrow's real prices are out (~13:10)
        # rather than at the next hourly nudge (14:00).
        self.async_on_remove(
            event.async_track_state_change_event(
                self.hass, [tomorrow_entity_id], self._handle_tomorrow_prices
            )
        )
        # Issue #158: the sale prices come from another Strømligning sensor,
        # which can turn "on" a few ms after the one above -- re-plan then.
        sale_entity_id = auto_detect_tomorrow_prices_entity_id(
            self.hass, hub_properties.TOMORROW_SPOT_EX_VAT_TRANSLATION_KEY
        )
        if sale_entity_id and sale_entity_id != tomorrow_entity_id:
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass, [sale_entity_id], self._handle_tomorrow_sale_prices
                )
            )

        # Price-difference threshold change (Node-RED: ha-select "PV batteri
        # ladning pris difference", gated 18:00-23:30). Issue #64: the sale
        # threshold too, issue #141: the full-charge price too. DIFF (issue #93): not only 18:00-23:30 -- see
        # _handle_price_difference_change(). The battery's minimum SoC
        # ("calculation only") too: the plan counts the charge from it, so a
        # new value re-plans at once instead of at the next hourly recheck.
        unconditional_watched = []
        for entity_id in (
            pv_properties.battery_price_difference_entity_id(self.hass, self._entry),
            pv_properties.battery_sell_price_difference_entity_id(self.hass, self._entry),
            pv_properties.battery_always_charge_price_entity_id(self.hass, self._entry),
            pv_properties.battery_min_soc_entity_id(self.hass, self._entry),
        ):
            if entity_id:
                unconditional_watched.append(entity_id)
        if unconditional_watched:
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass, unconditional_watched, self._handle_price_difference_change
                )
            )

        # Daily at 23:00 -- unconditional, window-gated (trivially true at
        # 23:00). Node-RED: inject "Kl 23".
        self.async_on_remove(
            event.async_track_time_change(
                self.hass,
                self._handle_unconditional_trigger,
                hour=_DAILY_TRIGGER_HOUR,
                minute=0,
                second=0,
            )
        )

        # PV forecast tomorrow >= 1, and the current status isn't already
        # one that should be left alone -- window-gated (Node-RED:
        # "Prognose for imorgen", outputInitially -- see module docstring).
        if self._forecast_tomorrow_entity_id:
            self.async_on_remove(
                event.async_track_state_change_event(
                    self.hass,
                    [self._forecast_tomorrow_entity_id],
                    self._handle_forecast_trigger,
                )
            )
            self._handle_forecast_trigger(None)  # outputInitially: true
        else:
            LOGGER.warning(
                "PwMngt: no PV forecast tomorrow entity configured "
                "(Options -> Solar PV Plant) -- '%s' will only recompute "
                "on a price-difference change or at 23:00",
                self.entity_description.key,
            )

    @callback
    def _handle_postpone(self) -> None:
        """The postpone_battery_charge button was pressed -- a toggle,
        same as Node-RED's own "Udskudt ?" node (see module docstring):
        already deferred -> back to "not_calculated"; anything else ->
        "no_deferred".

        DIFF (issue #18): postponing also stops a running charge_now_*
        command. Node-RED left it running -- data/battery_charge_level.py
        only re-decides (and stops) while the status is "yes_today", so
        nothing would ever stop it."""
        cancelled = self._attr_native_value == _STATUS_DEFERRED
        # Issue #105: postponing (or cancelling it) ends a manual target.
        self._manual = None
        self._auto_plan = None
        if cancelled:
            self._attr_native_value = _STATUS_NOT_CALCULATED
        else:
            self._attr_native_value = _STATUS_DEFERRED
            self._stop_running_charge()
        self._clear_plan()
        self.async_write_ha_state()
        if cancelled:
            # Issue #44 (Node-RED: trigger "Udskydning annulleres", outside
            # the evening window too): decide again right away, so a
            # cancellation late in the evening still gives tonight's plan.
            self._run()

    @callback
    def _handle_battery_mode_change(self, state_event) -> None:
        """Issue #52 -- see module docstring. Only a real switch between
        "auto" and "manual" counts; a restore at startup (no old state)
        or unavailable leaves the status alone."""
        old_state = state_event.data.get("old_state")
        new_state = state_event.data.get("new_state")
        if old_state is None or new_state is None:
            return
        if old_state.state == "auto" and new_state.state == "manual":
            self._attr_native_value = _STATUS_NOT_CALCULATED
            self._clear_plan()
            self._stop_running_charge()
            self.async_write_ha_state()
        elif old_state.state == "manual" and new_state.state == "auto":
            self._run()

    def _clear_plan(self) -> None:
        """Clear the plan's attributes -- all but today's covered hours
        (_TODAY_COVERED_KEYS, issue #187), which only midnight replaces."""
        previous = self._attr_extra_state_attributes
        self._attr_extra_state_attributes = {
            key: previous.get(key) if key in _TODAY_COVERED_KEYS else None
            for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
        }

    def _stop_running_charge(self) -> None:
        """Set battery_command to "internal" if a charge_now_* command is
        running -- same "Lader vi ?" gate as data/battery_charge_level.py,
        so the sell decision's or the hold's own command is left alone."""
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state not in _ACTIVE_CHARGE_COMMANDS:
            return
        async_dispatcher_send(
            self.hass, signal_set_battery_command(self._entry.entry_id), _COMMAND_INTERNAL
        )

    async def _async_catch_up_midnight(self, plan_date: str | None) -> None:
        """Issue #246: Home Assistant was down at midnight, so the restored
        plan never got _handle_midnight() -- it stood as "yes_tomorrow" all
        night and nothing was charged (Kasper 2027-01-02). One midnight
        missed: do its work now. A plan whose day is over -- "yes_today"
        from yesterday, or anything older -- is dropped instead."""
        if plan_date is None:
            # Stored by a version before #246: the last write is the best guess.
            last_state = await self.async_get_last_state()
            if last_state is None:
                return
            plan_date = dt_util.as_local(last_state.last_updated).date().isoformat()
        missed = missed_midnights(plan_date, dt_util.now().date())
        if missed == 0:
            self._plan_date = plan_date
            return
        before = self._attr_native_value
        if before == _STATUS_YES_TODAY or missed > 1:
            self._attr_native_value = _STATUS_NOT_CALCULATED
            self._clear_plan()
        else:
            self._roll_over_midnight()
        if self._attr_native_value != before:
            LOGGER.info(
                "PwMngt: Home Assistant was down at midnight -- the battery charge plan went from '%s' to '%s'",
                before,
                self._attr_native_value,
            )

    @callback
    def _handle_midnight(self, _now=None) -> None:
        """Local midnight (Node-RED: inject "Midnat"). Three independent
        checks, same as Node-RED's own three parallel branches off that
        inject (plus one addition):
        - "yes_tomorrow" -> "yes_today" (Node-RED: "Ja (i morgen) -
          true?" -> "Ja (i dag)"): last evening's "tomorrow" plan is now
          tonight's. The hour_0.._23 cheap-hour flags carry forward
          unchanged; avg_cheapest_hours/avg_most_expensive_hours/
          price_difference do NOT (Node-RED's own "Ja (i dag)" ha-sensor
          node only lists hour0..hour23 in its own attributes -- so
          those three clear to None here too).
        - "no_price"/"no_surplus" -> "not_calculated" (Node-RED: "Nej"
          -> "Ikke beregnet"): fully cleared, ready for the next
          scheduled recompute.
        - "no_deferred" -> "not_calculated": Claus's own addition
          (2026-10-14), not part of Node-RED's own Midnat chain -- see
          module docstring.
        Any other status (already "yes_today", "not_calculated",
        "no_charge_needed") is left alone. Issue #43: tonight's charge
        target carries over with the hours (carry_to_today()).
        """
        if self._roll_over_midnight():
            self.async_write_ha_state()

    def _roll_over_midnight(self) -> bool:
        """_handle_midnight()'s work, also done at startup when Home
        Assistant was down at midnight (issue #246). True when something
        changed."""
        self._plan_date = dt_util.now().date().isoformat()
        self._prune_manual()
        direct_hours = sun_sale_hours(self._attr_native_value, self._attr_extra_state_attributes)
        status, attributes = carry_to_today(
            self._attr_native_value or _STATUS_NOT_CALCULATED, self._attr_extra_state_attributes
        )
        if status == _STATUS_YES_TODAY and self._attr_native_value == _STATUS_YES_TOMORROW:
            # Issue #187: last evening's grid charged plan is today's now.
            attributes["today_covered_date"] = dt_util.now().date().isoformat()
            attributes["today_covered_hours"] = list(attributes.get("covered_hours") or [])
            attributes["today_day_hours"] = list(attributes.get("day_hours") or [])
        if direct_hours:
            attributes["today_direct_date"] = dt_util.now().date().isoformat()
            attributes["today_direct_hours"] = direct_hours
        if status == self._attr_native_value and not direct_hours:
            return False
        self._attr_native_value = status
        self._attr_extra_state_attributes = attributes
        return True

    def _prune_manual(self) -> None:
        """Issue #105: forget a manual target (and its snapshot) once its
        night is over."""
        today = dt_util.now().date().isoformat()
        if self._manual is not None and str(self._manual.get("night")) < today:
            self._manual = None
        if self._auto_plan is not None and str(self._auto_plan.get("night")) < today:
            self._auto_plan = None

    def _tomorrow_prices_out(self) -> bool:
        state = self.hass.states.get(self._tomorrow_entity_id) if self._tomorrow_entity_id else None
        return state is not None and state.state == "on"

    @callback
    def _handle_manual_target(self, target: float | None) -> None:
        """Issue #105: the user's own charge target (%) for the night, or
        None to go back to the automation's -- see the module docstring."""
        now = dt_util.now()
        self._prune_manual()
        night = manual_night(
            self._attr_native_value or _STATUS_NOT_CALCULATED,
            self._attr_extra_state_attributes,
            now,
            self._tomorrow_prices_out(),
        )
        if night is None:
            LOGGER.warning("PwMngt: no night charge plan to change right now -- manual target ignored")
            return
        tonight = night == now.date().isoformat()
        if target is None:
            self._manual = None
            snapshot = self._auto_plan if self._auto_plan and self._auto_plan.get("night") == night else None
            self._auto_plan = None
            if tonight:
                self._restore_auto_plan_tonight(snapshot)
            else:
                if snapshot is not None:
                    self._attr_native_value = snapshot["status"]
                    self._attr_extra_state_attributes = {
                        key: snapshot["attributes"].get(key)
                        for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
                    }
                    self.async_write_ha_state()
                self._run()
            return
        self._manual = {"night": night, "target": min(_MANUAL_CHARGE_CEILING, max(float(target), 0.0))}
        if tonight:
            self._apply_manual_tonight(now)
        else:
            self._run(force=True)

    def _restore_auto_plan_tonight(self, snapshot: dict[str, Any] | None) -> None:
        """Issue #105: reset during the night -- back to the automation's
        plan as midnight left it (the running night can't be planned
        again: tomorrow's prices are not out)."""
        if snapshot is None:
            status, attributes = _STATUS_NOT_CALCULATED, {}
        else:
            status, attributes = carry_to_today(snapshot["status"], snapshot["attributes"])
        current = self._attr_extra_state_attributes
        restored = {key: attributes.get(key) for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES}
        restored.update({key: current.get(key) for key in _RUNTIME_ATTRIBUTES})
        for key in _MANUAL_ATTRIBUTES:
            restored[key] = None
        self._attr_native_value = status
        self._attr_extra_state_attributes = restored
        if status != _STATUS_YES_TODAY:
            self._stop_running_charge()
        self.async_write_ha_state()

    def _apply_manual_tonight(self, now: Any) -> None:
        """Issue #105: a manual target for the night that is running -- the
        standing plan gets it, charged in the cheapest of the night's
        remaining hours (today's prices); at or below the min SoC the grid
        charge stops for the rest of the night."""
        assert self._manual is not None
        night = self._manual["night"]
        target = float(self._manual["target"])
        current = dict(self._attr_extra_state_attributes)
        if self._auto_plan is None or self._auto_plan.get("night") != night:
            self._auto_plan = {
                "night": night,
                "status": self._attr_native_value or _STATUS_NOT_CALCULATED,
                "attributes": current,
            }
        auto_status, auto_attributes = carry_to_today(
            self._auto_plan["status"], self._auto_plan["attributes"]
        )
        plan: dict[str, Any] = {key: None for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES}
        if auto_status == _STATUS_YES_TODAY:
            plan.update({key: auto_attributes.get(key) for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES})
        plan.update({key: current.get(key) for key in _RUNTIME_ATTRIBUTES})
        plan.update(
            {
                "sale_hours": [],
                "sale_floors": [],
                "sale_kwh": 0.0,
                "sale_pv_kwh": 0.0,
                "sale_profit": 0.0,
                "manual_target": target,
                "manual_night": night,
                "auto_charge_target": auto_charge_target(auto_status, auto_attributes),
                "auto_status": auto_status,
                **auto_sale(auto_attributes),
            }
        )
        for hour in range(24):
            plan[f"hour_{hour}"] = False
        if target > pv_properties.battery_min_soc(self.hass, self._entry):
            needed = charge_hours_needed(
                target,
                self._read_float_pv(pv_properties.battery_size_entity_id, 0.0) or 0.0,
                effective_max_charge(
                    self._read_float_pv(pv_properties.battery_max_charge_effect_entity_id, None)
                ),
            )
            prices = hub_properties.electricity_prices_today(
                self.hass, self._entry, now.strftime("%Y-%m-%d"), surcharge=False
            )
            shares = get_budget(self._entry.entry_id).car_shares(night)
            for hour in tonight_hours(prices, now.hour, needed, shares):
                plan[f"hour_{hour}"] = True
            plan["charge_target"] = target
            status = _STATUS_YES_TODAY
        else:
            status = _STATUS_NOT_CALCULATED
            self._stop_running_charge()
        self._attr_native_value = status
        self._attr_extra_state_attributes = plan
        self.async_write_ha_state()

    @callback
    def _handle_charge_watchdog(self, watchdog: dict) -> None:
        """Issue #37: the charge watchdog's state, for the battery card --
        whatever the status (a manual charge has its own)."""
        attributes = dict(self._attr_extra_state_attributes)
        attributes["charge_watchdog"] = watchdog
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    @callback
    def _handle_hour_marked(self, mark: str, hour: int, tonight: bool = False) -> None:
        """Issue #24: keep skipped_hours/extended_hours for the battery
        card while tonight's plan runs. A charge in a skipped hour (the SoC
        fell further, so the plan started it after all) takes it off the
        skipped list again."""
        if tonight:
            self._mark_tonight_hour(mark, hour)
            return
        if self._attr_native_value != "yes_today":
            return
        attributes = dict(self._attr_extra_state_attributes)
        skipped = list(attributes.get("skipped_hours") or [])
        extended = list(attributes.get("extended_hours") or [])
        if mark == HOUR_MARK_SKIPPED and hour not in skipped:
            skipped.append(hour)
        elif mark == HOUR_MARK_EXTENDED and hour not in extended:
            extended.append(hour)
        elif mark == HOUR_MARK_CHARGED and hour in skipped:
            skipped.remove(hour)
        else:
            return
        attributes["skipped_hours"] = sorted(skipped)
        attributes["extended_hours"] = sorted(extended)
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    def _mark_tonight_hour(self, mark: str, hour: int) -> None:
        """Issue #168: the same for today's charge hours (#75/#159), in
        their own list -- tomorrow's plan can have the same hour."""
        if self._attr_native_value != _STATUS_YES_TOMORROW:
            return
        attributes = dict(self._attr_extra_state_attributes)
        skipped = list(attributes.get("today_skipped_hours") or [])
        if mark == HOUR_MARK_SKIPPED and hour not in skipped:
            skipped.append(hour)
        elif mark == HOUR_MARK_CHARGED and hour in skipped:
            skipped.remove(hour)
        else:
            return
        attributes["today_skipped_hours"] = sorted(skipped)
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    @callback
    def _handle_day_end(self, _now=None) -> None:
        """16:55 (Node-RED: inject "16:55" -> "Ja (i dag)" ->
        ha-sensor "Ikke beregnet" -> "Lader vi ?" -> "Intern", tab
        "Batteri styring NY"): today's planned hours (0-16) are over, so a
        "yes_today" that is still standing -- the target wasn't reached --
        goes back to "not_calculated" for the evening's recompute, and a
        grid charge still running is stopped. A manual "Charge now" (issue
        #17) runs on: select.py ignores the automation's "internal" then.
        Not gated by battery_mode, same as _handle_midnight()."""
        if self._attr_native_value != "yes_today":
            return
        self._finish_plan(target_reached=False)
        self._stop_running_charge()

    @callback
    def _handle_target_reached(self) -> None:
        """data/battery_charge_level.py says the battery's SoC has reached
        its target while status was "yes_today" (Node-RED: the "SOC >=
        target" gate, "Lader vi?"/"Intern" reset chain) -- tonight's grid
        charge is done, so go back to "not_calculated" for the next
        scheduled recompute -- issue #223: in the afternoon right away, the
        coming night waited for this plan."""
        self._finish_plan(target_reached=True)
        if self._in_hourly_recheck_window():
            self._schedule_recheck()

    def _finish_plan(self, target_reached: bool) -> None:
        """Back to "not_calculated", keeping how tonight's plan ended in
        last_charge (issue #24) for the battery card."""
        attributes = self._attr_extra_state_attributes
        last_charge = {
            "finished": dt_util.now().isoformat(timespec="seconds"),
            "target_reached": target_reached,
            # Issue #43: what tonight's charge went to.
            "target": attributes.get("charge_target") or self._read_target(),
            "hours": [hour for hour in range(24) if attributes.get(f"hour_{hour}") is True],
            "skipped_hours": list(attributes.get("skipped_hours") or []),
            "extended_hours": list(attributes.get("extended_hours") or []),
        }
        self._attr_native_value = _STATUS_NOT_CALCULATED
        self._attr_extra_state_attributes = {
            key: None for key in PwM_BATTERY_CHARGE_DECISION_ATTRIBUTES
        }
        self._attr_extra_state_attributes["last_charge"] = last_charge
        # Issue #187: the charge ended, but the day it was for goes on.
        for key in _TODAY_COVERED_KEYS:
            self._attr_extra_state_attributes[key] = attributes.get(key)
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_hourly_recheck()
        if self._pending_price_change is not None:
            self._pending_price_change()
            self._pending_price_change = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_hourly_recheck(self, _now=None) -> None:
        """Hourly nudge -- see module docstring. Node-RED's own fixed
        30 s delay happens before the status read, not before this
        trigger itself."""
        self._record_plan_end()
        self._schedule_recheck()

    def _schedule_recheck(self) -> None:
        self._cancel_hourly_recheck()
        self._pending_hourly_recheck = event.async_call_later(
            self.hass,
            _HOURLY_RECHECK_FIRST_DELAY_SECONDS,
            self._handle_hourly_recheck_after_first_delay,
        )

    @callback
    def _handle_hourly_recheck_after_first_delay(self, _now=None) -> None:
        self._pending_hourly_recheck = None
        if self._attr_native_value not in _HOURLY_RECHECK_STATUSES:
            return
        if not self._in_hourly_recheck_window():
            return
        self._pending_hourly_recheck = event.async_call_later(
            self.hass,
            _HOURLY_RECHECK_SECOND_DELAY_SECONDS,
            self._handle_hourly_recheck_run,
        )

    @callback
    def _handle_hourly_recheck_run(self, _now=None) -> None:
        self._pending_hourly_recheck = None
        if self._attr_native_value == _STATUS_YES_TODAY and self._grid_charge_running():
            # Issue #223: today's last charge hour just ended, or it is
            # topping up/balancing -- data/battery_charge_level.py only stops
            # the charge itself while the status is still "yes_today".
            self._pending_hourly_recheck = event.async_call_later(
                self.hass, _PRICE_CHANGE_RETRY_SECONDS, self._handle_hourly_recheck_after_first_delay
            )
            return
        self._run()

    def _cancel_hourly_recheck(self) -> None:
        if self._pending_hourly_recheck is not None:
            self._pending_hourly_recheck()
            self._pending_hourly_recheck = None

    def _in_hourly_recheck_window(self) -> bool:
        now = dt_util.now()
        return (
            _HOURLY_RECHECK_WINDOW_START
            <= (now.hour, now.minute)
            <= _HOURLY_RECHECK_WINDOW_END
        )

    def _in_evening_window(self) -> bool:
        now = dt_util.now()
        return _EVENING_WINDOW_START <= (now.hour, now.minute) <= _EVENING_WINDOW_END

    @callback
    def _handle_tomorrow_prices(self, state_event) -> None:
        """Issue #75: tomorrow's real prices just came out -- plan now when
        no plan is standing. A "yes_today" waits for the 14:00 nudge as
        before, so today's own plan isn't replaced any earlier."""
        old_state = state_event.data.get("old_state")
        new_state = state_event.data.get("new_state")
        if new_state is None or new_state.state != "on":
            return
        if old_state is not None and old_state.state == "on":
            return
        if self._attr_native_value != _STATUS_NOT_CALCULATED:
            return
        self._run()

    @callback
    def _handle_tomorrow_sale_prices(self, state_event) -> None:
        """Issue #158: tomorrow's sale prices just came out -- re-plan when
        the standing plan for tomorrow was made without them. Today's own
        plan ("yes_today") is left alone, as _handle_tomorrow_prices does."""
        new_state = state_event.data.get("new_state")
        if new_state is None or new_state.state != "on":
            return
        if not self._planned_without_sale_prices:
            return
        if self._attr_native_value in _SKIP_RECOMPUTE_STATUSES or self._attr_native_value == _STATUS_YES_TODAY:
            return
        self._run()

    @callback
    def _handle_price_difference_change(self, _event_or_time=None) -> None:
        """Issue #93 (Claus 2026-11-16): a changed price difference re-plans
        right away, not only in Node-RED's 18:00-23:30 window -- the plan is
        made when tomorrow's prices are out (~13:10, #75), and _run() does
        nothing before that. Two exceptions: today's own plan ("yes_today")
        isn't replaced before 14:00 (as #75), and a running grid charge is
        waited out (re-planning could take away the hour it charges in),
        trying again every _PRICE_CHANGE_RETRY_SECONDS."""
        if self._pending_price_change is not None:
            self._pending_price_change()
            self._pending_price_change = None
        now = dt_util.now()
        if (now.hour, now.minute) > _EVENING_WINDOW_END:
            return
        if (
            self._attr_native_value == "yes_today"
            and (now.hour, now.minute) < _PRICE_CHANGE_KEEP_TODAY_UNTIL
        ):
            return
        if self._grid_charge_running():
            self._pending_price_change = event.async_call_later(
                self.hass, _PRICE_CHANGE_RETRY_SECONDS, self._handle_price_difference_retry
            )
            return
        self._run()

    @callback
    def _handle_price_difference_retry(self, _now=None) -> None:
        self._pending_price_change = None
        self._handle_price_difference_change()

    @callback
    def _cancel_car_replan(self) -> None:
        if self._pending_car_replan is not None:
            self._pending_car_replan()
            self._pending_car_replan = None

    @callback
    def _handle_car_hours_changed(self) -> None:
        """Issue #198 (Claus 2026-12-24): a car ordered after the plan was
        made re-plans it, until midnight. Waits a little, since an order is
        often followed by a changed end hour or a new reading of the car."""
        self._cancel_car_replan()
        self._pending_car_replan = event.async_call_later(
            self.hass, _CAR_REPLAN_DELAY_SECONDS, self._replan_for_cars
        )

    @callback
    def _handle_car_battery_ended(self) -> None:
        """Issue #200: a car has charged from the battery -- the night starts
        from a lower SoC than planned, so it is planned again."""
        self._car_battery_used = True
        self._handle_car_hours_changed()

    @callback
    def _replan_for_cars(self, _now=None) -> None:
        """As _handle_price_difference_change(): today's own plan stays until
        14:00, and a running grid charge is waited out."""
        self._pending_car_replan = None
        battery_used, self._car_battery_used = self._car_battery_used, False
        now = dt_util.now()
        if (now.hour, now.minute) >= _CAR_REPLAN_UNTIL:
            return
        if self._attr_native_value == _STATUS_YES_TODAY and (now.hour, now.minute) < _PRICE_CHANGE_KEEP_TODAY_UNTIL:
            return
        planned = {
            int(hour): float(share)
            for hour, share in (self._attr_extra_state_attributes.get("charge_hour_shares") or {}).items()
        }
        night = (now + timedelta(days=1)).date().isoformat()
        shares_changed = shares_differ(planned, get_budget(self._entry.entry_id).car_shares(night))
        if not shares_changed and not battery_used:
            return
        if self._grid_charge_running():
            self._car_battery_used = battery_used
            self._pending_car_replan = event.async_call_later(
                self.hass, _PRICE_CHANGE_RETRY_SECONDS, self._replan_for_cars
            )
            return
        # force: the user's own target (#105) keeps its percent, only its hours
        # are picked again.
        self._run(force=True)

    def _grid_charge_running(self) -> bool:
        entity_id = pv_properties.battery_command_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        return state is not None and state.state in _ACTIVE_CHARGE_COMMANDS

    @callback
    def _handle_unconditional_trigger(self, _event_or_time=None) -> None:
        if self._in_evening_window():
            self._run()

    @callback
    def _handle_forecast_trigger(self, _state_event) -> None:
        if not self._in_evening_window():
            return
        forecast = read_float_state(
            self.hass.states.get(self._forecast_tomorrow_entity_id)
        )
        if forecast is None or forecast < _FORECAST_TOMORROW_THRESHOLD:
            return
        if self._attr_native_value in _SKIP_RECOMPUTE_STATUSES:
            return
        self._run()

    @callback
    def _run(self, force: bool = False) -> None:
        """One planning run for tomorrow's prices. Issue #105: a manual
        target for that night is applied, and a plan already made with it
        is left alone (force: the user just changed it)."""
        if pv_properties.is_battery_mode_manual(self.hass, self._entry):
            # select.battery_mode (select.py) is "manual" -- the whole
            # charge/no-charge automation is switched off (Claus,
            # 2026-10-14). Leave the sensor exactly as it is.
            return

        if day_hours_left(
            self._attr_native_value or _STATUS_NOT_CALCULATED,
            self._attr_extra_state_attributes,
            dt_util.now(),
        ):
            # Issue #223: today's own charge first -- see module docstring.
            return

        self._prune_manual()
        night = (dt_util.now() + timedelta(days=1)).date().isoformat()
        manual = self._manual if self._manual and self._manual.get("night") == night else None
        if (
            manual is not None
            and not force
            and self._attr_extra_state_attributes.get("manual_night") == night
        ):
            return

        tomorrow_entity_id = getattr(self, "_tomorrow_entity_id", None)
        state = self.hass.states.get(tomorrow_entity_id) if tomorrow_entity_id else None
        if state is None or state.state != "on":
            # Node-RED: throws ("No electricity price data available for
            # tomorrow") and produces no output. Leave the sensor as is.
            return

        raw_prices = state.attributes.get("prices")
        if not isinstance(raw_prices, list) or not raw_prices:
            return

        prices: list[float | None] = [None] * 24
        for index, item in enumerate(raw_prices[:24]):
            try:
                prices[index] = round(float(item["price"]), 2)
            except (TypeError, KeyError, ValueError):
                return
        if prices[23] is None and prices[22] is not None:
            # DST: an hour can be missing on the day the clock changes.
            prices[23] = prices[22]
        if any(p is None for p in prices):
            return

        battery_target = self._read_target()
        if battery_target is None:
            # battery_nightly_target hasn't computed a value yet -- see
            # _read_target()'s own docstring. Leave the sensor as is and
            # wait for the next trigger instead of locking in a wrong
            # result from a 0 that only means "not ready".
            return

        sale_prices_tomorrow = self._read_sale_prices_tomorrow()
        self._planned_without_sale_prices = sale_prices_tomorrow is None
        inputs = BatteryChargeInputs(
            prices_tomorrow=prices,  # type: ignore[arg-type]
            battery_max_charge_raw=self._read_float_pv(
                pv_properties.battery_max_charge_effect_entity_id, None
            ),
            billing_method=self._read_state_hub(
                hub_properties.billing_method_entity_id, ""
            ),
            expected_solar_tomorrow_8_16=self._read_solar_forecast_tomorrow_8_16(),
            battery_min_soc=pv_properties.battery_min_soc(self.hass, self._entry),
            day_consumption=self._read_consumption_daytime_adjusted(),
            night_consumption=self._read_consumption(
                "nighttime_average_adjusted"
            ) or self._read_consumption("nighttime_average"),
            night_consumption_raw=self._read_consumption("nighttime_average"),
            evening_consumption=self._read_consumption("evening_average"),
            evening_consumption_adjusted=self._read_consumption("evening_average_adjusted"),
            late_evening_consumption=self._read_consumption(
                "late_evening_average_adjusted"
            ) or self._read_consumption("late_evening_average"),
            day_hourly_consumption=self._read_hourly_list(
                pv_properties.consumption_data_entity_id, "day_hourly_average_adjusted"
            ),
            pv_hourly_tomorrow=self._read_hourly_list(
                pv_properties.solar_data_entity_id, "pv_forecast_hourly_6_17_tomorrow"
            ),
            pv_forecast_17_21_tomorrow=self._read_solar_forecast_tomorrow_8_16(
                "pv_forecast_17_21_tomorrow"
            ),
            battery_size=self._read_float_pv(pv_properties.battery_size_entity_id, 0.0) or 0.0,
            battery_target=battery_target,
            price_difference_threshold=self._read_float_pv(
                pv_properties.battery_price_difference_entity_id, _PRICE_DIFFERENCE_FALLBACK
            ),
            previous_status=self._attr_native_value or "not_calculated",
            sale_prices_tomorrow=sale_prices_tomorrow,
            sale_price_difference=self._read_float_pv(
                pv_properties.battery_sell_price_difference_entity_id, 0.0
            ) or 0.0,
            always_charge_price=self._read_float_pv(
                pv_properties.battery_always_charge_price_entity_id, 0.0
            ) or 0.0,
            prices_today_remaining=self._read_prices_today_remaining(),
            today=dt_util.now().strftime("%Y-%m-%d"),
            battery_factor=pv_properties.battery_factor(self.hass, self._entry),
            battery_sale_factor=pv_properties.battery_sale_factor(self.hass, self._entry),
            charge_shares=get_budget(self._entry.entry_id).car_shares(night),
        )
        tenants_hourly: list[float] | None = None
        tenants_source: str | None = None
        if pv_properties.tenants_cover_on(self.hass, self._entry):
            # Issue #187: plan for the tenants as well.
            expected, tenants_source = pv_properties.tenants_expected_kwh(
                self.hass, self._entry, tomorrow=True
            )
            tenants_hourly = tenants_hourly_kwh(
                expected, inputs.battery_size, inputs.battery_factor
            )
            with_tenants = add_tenants(inputs, tenants_hourly)
            if with_tenants is None:
                tenants_source = TENANTS_SOURCE_LEFT_OUT
            else:
                inputs = with_tenants
                tenants_source = tenants_source or TENANTS_SOURCE_FALLBACK
        now = dt_util.now()
        soc_entity_id = pv_properties.battery_soc_entity_id(self.hass, self._entry)
        soc = read_float_state(self.hass.states.get(soc_entity_id)) if soc_entity_id else None
        sale_floors = self._read_today_sale_floors()
        hold_floors = self._read_today_hold_floors(now)

        def evening_of(plan_inputs: BatteryChargeInputs) -> float | None:
            return (
                plan_inputs.evening_consumption_adjusted
                if plan_inputs.evening_consumption_adjusted is not None
                else plan_inputs.evening_consumption
            )

        evening = evening_of(inputs)

        def start_soc_with(plan_inputs: BatteryChargeInputs):
            def start_soc_for(charge_hours: frozenset[int]) -> float | None:
                # Reads sale_floors when called -- issue #183 revises them below.
                return expected_start_soc(
                    soc,
                    now.hour,
                    now.minute,
                    plan_inputs.day_hourly_consumption,
                    evening_of(plan_inputs),
                    plan_inputs.late_evening_consumption,
                    plan_inputs.battery_size,
                    plan_inputs.battery_factor,
                    plan_inputs.battery_min_soc,
                    charge_hours,
                    sale_floors,
                    hold_floors,
                )

            return start_soc_for

        start_soc_for = start_soc_with(inputs)

        status, attributes = plan_with_today_charge(inputs, start_soc_for)
        revision: SaleRevision | None = None
        if manual is None and status == _STATUS_YES_TOMORROW and sale_floors:
            # Issue #183: keep what today's sale would sell for less than
            # the night charge it saves -- then plan the night again from
            # the higher SoC.
            path = expected_soc_path(
                soc,
                now.hour,
                now.minute,
                inputs.day_hourly_consumption,
                evening,
                inputs.late_evening_consumption,
                inputs.battery_size,
                inputs.battery_factor,
                frozenset(attributes.get("today_charge_hours") or []),
                sale_floors,
                hold_floors,
            )
            revision = revise_today_sale(
                sale_floors,
                now.hour,
                path or [],
                hub_properties.sale_prices_today(self.hass, inputs.today),
                night_charge_chunks(
                    attributes,
                    inputs.prices_tomorrow,
                    inputs.prices_today_remaining,
                    inputs.battery_size,
                    inputs.battery_factor,
                    effective_max_charge(inputs.battery_max_charge_raw),
                    inputs.battery_sale_factor,
                    inputs.charge_shares,
                ),
                inputs.sale_price_difference,
                inputs.battery_size,
                inputs.battery_factor,
                inputs.battery_sale_factor,
            )
            if revision is not None:
                LOGGER.info(
                    "PwMngt: today's sale keeps %s -- the night charge it saves costs more than the sale earns",
                    ", ".join(f"{kept.kwh} kWh at {kept.hour}:00" for kept in revision.kept),
                )
                sale_floors = revision.floors
                status, attributes = plan_with_today_charge(inputs, start_soc_for)
        self._apply_sale_revision(attributes, revision, inputs.today)
        tenants_attributes = self._tenants_attributes(
            status,
            attributes,
            inputs,
            tenants_hourly,
            tenants_source,
        )
        attributes.update(tenants_attributes)
        if manual is not None:
            # Issue #105: the automation's own plan stays as the snapshot
            # "reset" goes back to, and as what the card says it would do.
            self._auto_plan = {"night": night, "status": status, "attributes": attributes}
            auto_status, auto_attributes = status, attributes
            status, attributes = plan_with_today_charge(
                replace(inputs, manual_target=float(manual["target"])), start_soc_for
            )
            attributes.update(tenants_attributes)
            attributes.update(
                {
                    "manual_target": float(manual["target"]),
                    "manual_night": night,
                    "auto_charge_target": auto_charge_target(auto_status, auto_attributes),
                    "auto_status": auto_status,
                    **auto_sale(auto_attributes),
                }
            )
        previous = self._attr_extra_state_attributes
        if inputs.today in (previous.get("today_covered_date"), previous.get("today_direct_date")):
            # Issue #187: today's covered hours outlive tomorrow's plan.
            attributes.update({key: previous.get(key) for key in _TODAY_COVERED_KEYS})
        if previous.get("today_charge_date") == attributes.get("today_charge_date") is not None:
            # Issue #168: a re-plan the same evening keeps the hours already
            # skipped.
            hours = attributes.get("today_charge_hours") or []
            attributes["today_skipped_hours"] = [
                hour for hour in previous.get("today_skipped_hours") or [] if hour in hours
            ] or None
        self._attr_native_value = status
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()

    def _tenants_attributes(
        self,
        status: str,
        attributes: dict[str, Any],
        inputs: BatteryChargeInputs,
        tenants_hourly: list[float] | None,
        tenants_source: str | None,
    ) -> dict[str, Any]:
        """Issue #187: the tenants' share of tonight's charge, for the
        battery card -- tenants_kwh, their expected kWh in the hours the
        plan covers from the battery (day_hours and covered_hours, where
        battery_hold covers them, tenants_allowed()), and tenants_soc, the
        same in points of the battery (times battery_factor, as the plan
        counts it); tenants_expected_kwh, their kWh tomorrow the plan
        counted with, and tenants_source (TENANTS_SOURCE_*). All None
        while "Cover tenants from battery" is off; 0 when tonight doesn't
        charge.

        Not the charge target's difference to a plan for the house alone
        (Claus 2026-12-13): that plan picks more hours from the cheaper
        charge and ends near the same target, so the tenants read as 1 %
        while they take ~14 kWh of the hours the plan covers."""
        result: dict[str, Any] = {
            "tenants_source": tenants_source,
            "tenants_expected_kwh": None,
            "tenants_soc": None,
            "tenants_kwh": None,
        }
        if tenants_source is None:
            return result
        if tenants_hourly is not None:
            result["tenants_expected_kwh"] = round(sum(tenants_hourly), 1)
        if tenants_source == TENANTS_SOURCE_LEFT_OUT or tenants_hourly is None:
            return result
        kwh = 0.0
        if auto_charge_target(status, attributes) > 0:
            hours = set(attributes.get("day_hours") or []) | set(attributes.get("covered_hours") or [])
            kwh = sum(tenants_hourly[hour] for hour in hours if 0 <= hour < 24)
        result["tenants_kwh"] = round(kwh, 1)
        result["tenants_soc"] = (
            round(kwh * inputs.battery_factor / inputs.battery_size * 100)
            if inputs.battery_size > 0
            else None
        )
        return result

    def _apply_sale_revision(
        self, attributes: dict[str, Any], revision: SaleRevision | None, today: str
    ) -> None:
        """Issue #183: today_sale_* -- today's sale hours and floors as this
        run revised them, for data/battery_data.py (None when this run
        changed nothing: Battery data keeps what it has) -- and sale_kept,
        what today's sale keeps in all, for the battery card."""
        previous = self._attr_extra_state_attributes or {}
        kept = list(previous.get("sale_kept") or []) if previous.get("sale_kept_date") == today else []
        attributes["today_sale_date"] = None
        attributes["today_sale_hours"] = None
        attributes["today_sale_floors"] = None
        if revision is not None:
            hours = sorted(revision.floors)
            attributes["today_sale_date"] = today
            attributes["today_sale_hours"] = hours
            attributes["today_sale_floors"] = [revision.floors[hour] for hour in hours]
            merged = {int(entry["hour"]): dict(entry) for entry in kept if isinstance(entry, dict)}
            for item in revision.kept:
                entry = merged.get(item.hour)
                if entry is None:
                    merged[item.hour] = {
                        "hour": item.hour,
                        "kwh": item.kwh,
                        "sale_price": item.sale_price,
                        "charge_price": item.charge_price,
                    }
                else:
                    entry["kwh"] = round(float(entry.get("kwh") or 0.0) + item.kwh, 2)
            kept = [merged[hour] for hour in sorted(merged)]
        attributes["sale_kept_date"] = today if kept else None
        attributes["sale_kept"] = kept or None

    # -- input readers (Node-RED fallback when missing/unknown) ----------

    def _read_float_pv(self, lookup, default: float | None) -> float | None:
        entity_id = lookup(self.hass, self._entry)
        value = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        return default if value is None else value

    def _read_state_hub(self, lookup, default: str) -> str:
        entity_id = lookup(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in ("unknown", "unavailable"):
            return default
        return state.state

    def _read_target(self) -> float | None:
        """None while battery_nightly_target hasn't computed a value yet
        (typically: solar_data's own coordinator hasn't run once since a
        restart). DIFF (Claus, 2026-10-14): Node-RED's own fallback here
        was `|| 0`, same issue as _read_consumption_daytime_adjusted()
        could have, but Claus hit this one in practice -- right after a
        restart, this ran before solar_data had computed anything, read
        target as 0, and incorrectly locked in "no_charge_needed" (0% of
        any battery needs 0 charge time) instead of waiting for a real
        value. _run() below now skips the whole run while this is None,
        same as it already does for missing tomorrow prices, rather than
        computing a wrong result from a 0 that only means "not ready"."""
        entity_id = pv_properties.battery_nightly_target_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _read_solar_forecast_tomorrow_8_16(
        self, attribute: str = "pv_forecast_8_16_tomorrow"
    ) -> float | None:
        entity_id = pv_properties.solar_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        try:
            value = state.attributes.get(attribute)
            return None if value is None else float(value)
        except (TypeError, ValueError):
            return None

    def _read_prices_today_remaining(self) -> dict[int, float]:
        """Issue #75: today's whole hours still ahead before 17:00 -- issue
        #159: and from TONIGHT_START_HOUR (hour -> kr/kWh, rounded like
        tomorrow's) -- the configured price entity's "prices", without
        PwMngt's surcharge: the same basis as Strømligning's "tomorrow"
        prices. Issue #170: the current hour too, in its first
        _CURRENT_HOUR_GRACE_MINUTES."""
        now = dt_util.now()
        prices = hub_properties.electricity_prices_today(
            self.hass, self._entry, now.strftime("%Y-%m-%d"), surcharge=False
        )
        first = now.hour if now.minute < _CURRENT_HOUR_GRACE_MINUTES else now.hour + 1
        return {
            hour: round(price, 2)
            for hour, price in prices.items()
            if hour >= first and (hour < _DAY_END_HOUR or hour >= TONIGHT_START_HOUR)
        }

    def _read_today_sale_floors(self) -> dict[int, float]:
        """Issue #166: today's sale hours -> the SoC each stops at, from
        Battery data (data/battery_data.py remembers them for the day and
        empties them at midnight). Empty when unknown."""
        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return {}
        hours = state.attributes.get("sale_hours")
        floors = state.attributes.get("sale_floors")
        if not isinstance(hours, list) or not isinstance(floors, list) or len(hours) != len(floors):
            return {}
        try:
            return {int(hour): float(floor) for hour, floor in zip(hours, floors)}
        except (TypeError, ValueError):
            return {}

    def _read_today_hold_floors(self, now: datetime) -> dict[int, float]:
        """Issue #166: today's remaining hours -> the min SoC Battery data
        plans for each (its min_soc_plan attribute, data/battery_plan.py),
        the sale hours left out -- _read_today_sale_floors() has them, and
        there the battery goes down to the floor rather than being held at
        it. Empty when unknown: the plan is only for showing and may be
        missing, and then the start SoC is counted as before."""
        # Imported here: battery_data imports this module.
        from .battery_data import RULE_SALE

        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        plan = state.attributes.get("min_soc_plan") if state is not None else None
        if not isinstance(plan, list):
            return {}
        today = now.date()
        floors: dict[int, float] = {}
        for entry in plan:
            try:
                start = dt_util.parse_datetime(str(entry.get("start")))
                floor = entry.get("floor")
                if start is None or floor is None or entry.get("rule") == RULE_SALE:
                    continue
                start = dt_util.as_local(start)
                if start.date() == today and start.hour >= now.hour:
                    floors[start.hour] = float(floor)
            except (AttributeError, TypeError, ValueError):
                continue
        return floors

    def _read_sale_prices_tomorrow(self) -> list[float] | None:
        """Issue #64/#72: tomorrow's sale prices (kr/kWh, hour 0-23) from
        hub_properties.sale_prices_tomorrow(), or None until tomorrow's
        real prices are out."""
        now = dt_util.now()
        prices = hub_properties.sale_prices_tomorrow(
            self.hass,
            now.strftime("%Y-%m-%d"),
            (now + timedelta(days=1)).strftime("%Y-%m-%d"),
        )
        if len(prices) < 23:
            return None
        result: list[float] = []
        for hour in range(24):
            # A DST day has 23 hours: the missing one takes the hour before.
            price = prices.get(hour, result[-1] if result else prices.get(hour + 1))
            if price is None:
                return None
            result.append(round(price, 2))
        return result

    def _read_consumption_daytime_adjusted(self) -> float | None:
        return self._read_consumption("daytime_average_adjusted")

    def _read_hourly_list(self, entity_id_of, attribute: str) -> list[float | None] | None:
        """Issue #59: one of the hourly lists (one value per _DAY_HOURS
        hour) on consumption_data or solar_data, or None."""
        entity_id = entity_id_of(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        values = state.attributes.get(attribute) if state is not None else None
        if not isinstance(values, list) or len(values) != len(_DAY_HOURS):
            return None
        result: list[float | None] = []
        for value in values:
            try:
                result.append(None if value is None else float(value))
            except (TypeError, ValueError):
                result.append(None)
        return result

    def _read_consumption(self, attribute: str) -> float | None:
        """One of consumption_data's averages (kWh), or None."""
        entity_id = pv_properties.consumption_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        try:
            value = state.attributes.get(attribute)
            return None if value is None else float(value)
        except (TypeError, ValueError):
            return None
