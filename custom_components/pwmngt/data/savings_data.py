"""Savings data: running totals (DKK) of money saved from having PV/
battery, plus the hourly purchase-price tracking that feeds them.

Port of three of Claus's Node-RED functions (tab "Ha data - opsætning"):
"gem sidste times priser" (unnamed node, inferred from its code -- shifts
"this hour"'s prices into "last hour" so the two functions below always
price a hour's energy at the rate that was actually in effect during it),
"Beregn indkøbspris med og uden PV", and "Beregn balance på ladning af
batteri fra grid". Only these three -- "Beregn forbrugspris museum &
andre lejere", "Beregn forbrugspris jordvarme" and "Beregn tabt fortjeneste
på PV mining" are Lundekrog-specific (museum tenant, geothermal heat pump,
mining rig) and stay in Claus's own Node-RED, same call as
prioriter_lejere and the sell-override boolean before it (Claus,
2026-10-15).

Entirely optional: every entity_map field this reads (ENTITY_KEY_
ELECTRICITY_TAX_FULL_RATE, the three hourly ENTITY_KEY_*_HOURLY counters
-- the house counter is the required ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL)
is Claus's own sensor setup, not derivable from anything else PwMngt has.
Left unmapped, the affected running totals simply never update (see
_handle_accumulate()). The "real" price is ENTITY_KEY_SPOT_ELECTRICITY_PRICE
(already used elsewhere) -- Claus, 2026-10-15: "det er det samme reelt
set" -- no separate field for it -- read via hub_properties.
electricity_price(), which adds Claus's configured kr/kWh surcharge on
top (added the same day, see that function's own docstring): his
supplier's markup isn't something the configured price sensor itself
knows about.

Reworked (Claus, 2026-10-16): "uden PV" no longer means "read a different
price sensor". The underlying commodity/spot price is the SAME with or
without PV -- the market price doesn't know or care how much solar you
have. The only real difference is electricity TAX (elafgift): without
PV, every kWh of household_consumption would have been bought from the
grid, so the household would cross Denmark's tax threshold faster than
it actually does (PV covers part of consumption, so actual grid_import is
lower). So purchase_price_real_without_pv is now: household_consumption
priced at the same real/surcharge-inclusive rate as purchase_price_real,
PLUS the electricity tax that hypothetical all-grid consumption would
have incurred, split across the full/reduced tax tiers using a running
monthly-or-quarterly (per select.<hub>_billing_period) cumulative of
household_consumption -- see hub_properties.billing_period_threshold_kwh()/
electricity_tax_reduced_enabled() and _tax_period_id()/
calculate_purchase_prices() below. The full tax rate comes from Claus's
own sensor (ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE, Strømligning); the
reduced rate is hardcoded (_REDUCED_ELECTRICITY_TAX_RATE) -- Claus says
it's always exactly that figure, not something to configure per install.
No tax tier is currently in effect in Denmark (everyone pays the reduced
rate regardless of volume as of 2026), but Claus expects the full-rate
tier to return 2028-01-01, hence building this now rather than when it
actually starts mattering.

Reworked again (Claus, 2026-10-16, same day): the four ENTITY_KEY_*_
HOURLY fields no longer point at a Home Assistant Utility Meter helper
read through its "last_period" attribute -- they now point straight at
the underlying raw, ever-increasing lifetime counter, and this module
derives each hour's own delta itself (see read_counter_delta()/
_read_counter()). Point: a Utility Meter helper is one more thing Claus
has to rebuild by hand whenever he swaps hardware (e.g. a new PV
inverter) that changes which entity the lifetime counter lives on.
Reading the raw counter directly needs its own reset/entity-swap
handling in return, which read_counter_delta() provides -- mirroring
data/consumption_data.py's own accumulate() helper (same-entity meter
reset) and its source_signature rebuild-on-swap logic (entity_map
repoint), the two places that pattern was already solved in this
codebase.

Dropped (Claus, 2026-10-15, same day): the "variable" purchase price and
price_agreement_savings (what a fixed-price agreement would have cost vs.
the variable price). Claus's own el_kobspris_variabel sensor turned out
to just be the same number as the real/surcharge-inclusive price above,
not a genuinely separate fixed-price-agreement figure -- so the
comparison it fed had nothing real to compare against. Revisit if Claus
ever wires up an actual fixed-price-agreement sensor; own_production_
savings and battery_charging_savings never depended on this at all, so
dropping it doesn't touch either.

Seeding from Node-RED (ENTITY_KEY_SEED_*, const.py): each of the 4 seeded
running totals (purchase_price_real, purchase_price_real_without_pv,
battery_grid_charge_sum, battery_grid_discharge_sum) optionally starts
from the current value of Claus's matching Node-RED sensor instead of 0,
so years of his own tracked savings aren't silently lost when PwMngt
takes over. own_production_savings/battery_charging_savings have no seed
field of their own -- they're derived from the 4 above instead (see next
paragraph).

Reworked (Claus, 2026-10-16, yet again the same day): _seed_ledger() used
to run only on this module's very first run ever (no restored PwMngt
state yet) -- the idea being that once PwMngt's own RestoreEntity-
persisted state exists, it's authoritative and the seed fields should
never be consulted again. In practice this backfired: the entity's first
run is whenever it's first *added*, which can happen before Claus has
even filled in the seed entity_map fields in the wizard -- that first,
seed-less run permanently "used up" the one-time seed opportunity, so
filling the seed fields in afterwards and re-running the wizard had no
effect at all, silently. Fixed by instead running _seed_ledger() on
*every* async_added_to_hass, with each field only ever pulled UP, never
down (see _seed_ledger()'s own docstring) -- so it's safe to re-run as
often as the wizard is, and a late or corrected seed sensor still takes
effect instead of being permanently locked out.

Issue #91 (Claus, 2026-11-16): a seed field is used once. Left in place,
it pulled the sums up again on every start -- after a wizard re-run, after
a pwmngt.adjust_savings correction (undoing it), or from a Node-RED sensor
still counting. So once a seed sensor has been read, the sums are saved
straight away (restore state) and the field is removed from the options;
the wizard then shows it empty. Picking a sensor again seeds once more.
A seed sensor without a value at startup is watched and used the first
time it gets one: Node-RED's sensors stay unavailable until Node-RED has
connected, minutes after PwMngt started, so waiting for the next start
never got there (Kasper, 2026-11-18). A seed field pointing at an entity
that doesn't exist at all is removed straight away. A seed is history,
not savings made today, so it moves the started periods' baselines along
and the day/month/year totals don't jump.

Why all 4 base sums (not just the two headline ones) have to be seeded
together: own_production_savings and battery_charging_savings are both a
running *high-water mark* of (bigger sum - smaller sum) -- lifetime
totals, not deltas. Seeding only the headline number while its underlying
sums restart at 0 would freeze it at the seeded value for months, until
the fresh sums grew large enough on their own to overtake it (Claus,
2026-10-15 design discussion).

Not ported (confirmed dead in the exported source): "Beregn indkøbspris
med og uden PV" reads select.pv_batteri_stromkilde into `stromkilde`, and
a whole soc_state/context-restore block (`saved`/`ha_attrs`/`har_saved`/
`src`/`har_gyldig_tidligere_tilstand`) -- neither is referenced anywhere
else in the function body.

Period savings (issue #53, Claus 2026-11-07): own_production_savings and
battery_charging_savings only ever rise, because Home Assistant's own
utility meters (today / this year) read any drop in their source as a
meter reset. So after a night of grid charging, battery_charging_savings
stands still for hours until the evening's discharge has earned the
charge back. PwMngt now keeps its own period totals instead -- today,
this month and this year, for both -- from the real differences
(purchase_price_real_without_pv - purchase_price_real, and
battery_grid_discharge_sum - battery_grid_charge_sum) minus that same
difference at the start of the period. They may go down (the battery's
"today" is negative after a night charge) and are state_class "total"
with last_reset at the period start, which Home Assistant's statistics
handle. The hour 23-24 is booked at 00:01, so a period only rolls over
after that run has booked it into the old period (see roll_periods()).
pwmngt.adjust_savings can move a period total too (it shifts the
period's baseline) -- e.g. to start "this year" from an existing utility
meter's value instead of 0.

Own production export (issue #164, Claus 2026-12-02, no Node-RED
counterpart): what the PV sent to the grid earned -- every hour's rise in
PwM PV's "Energy export" (found by unique_id) x that hour's sale price
(hub_properties.sale_price_now(), Strømligning's sale price for surplus
production without VAT, shifted at +60 s like the purchase price),
whether the PV went straight out (charging blocked, a full battery) or
the battery sold it. The battery's grid-share sale is left out -- it is
in battery_charging_export (issue #177). Unlike the two above it may fall (a
negative sale price), has no high-water mark, and it is part of Total
export (issue #177), with today / this month / this year as the other kinds.
battery_sale_pv_kwh/battery_sale_pv_revenue show the PV part of the
battery's sales.

Battery charging export (issue #177, Claus 2026-12-03, no Node-RED
counterpart): Battery charging savings is split in two. The battery's
grid energy is a pool -- the grid charge goes in (kWh bought, losses
included, and its cost), and the grid-share discharge takes kWh x the
pool's average price out (book_grid_pool()). What the house used is
Battery charging savings (its purchase price minus that cost), what was
sold is Battery charging export (the sale price minus that cost); the
losses left when the pool empties are split by what each took. So a
night's charge no longer pulls Battery charging savings down until it is
used, and a charge that is sold doesn't stay there as a cost. The total
is the same as before, apart from the cost of the grid energy still in
the battery. The export may fall and has no high-water mark; it starts at 0 -- sales before 0.5.80 stay in Battery
charging savings (Claus). The PV part of the battery's sales stays in Own
production export. Total savings is the two savings only (Own production
savings + Battery charging savings); the two exports have their own "Total
export".

House consumption (issue #204, Claus 2026-12-16): the purchase runs
read the house's own consumption from ENTITY_KEY_PROPERTY_CONSUMPTION_
TOTAL -- the counter behind the inverter's meter the plans use, without
tenants. The separate "household total" field is gone: its wording let a
counter that already held the tenants be picked, and with Main meter
power (#187) they were added again, so every hour of the tenants' use
was booked as own production. The tenants come from the main meter only.

| Node-RED sensor | PwMngt |
|---|---|
| sensor.strom_forbrug_husstand_pr_time | wizard field "Total property consumption" (property_consumption_total) |
| (none) | sensor "Own production export" (hub "PwM", since installation) |
| (none) | sensors "Own production export today / this month / this year" |
| (none) | sensor "Battery charging export" (hub "PwM", since 0.5.80) |
| (none) | sensors "Battery charging export today / this month / this year" |
| (none) | sensor "Total export" (Own production export + Battery charging export) |

Triggers: every hour, on the hour (00:00-23:00), all day. Two separately-
delayed runs off that same trigger, exactly matching Claus's own delay
nodes (randomFirst/randomLast on Node-RED's "delay" pauseType are inert,
same as already noted in data/battery_charge_level.py's docstring -- not
ported): +60 s shifts the prices (must run before the functions below, so
they see the hour that just ended's price, not whatever the price sensors
already moved on to); +75 s runs both accumulation functions, reading
whatever the shift step produced 15 seconds earlier.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er, event
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import (
    ExtraStoredData,
    RestoreEntity,
    async_get as async_get_restore_state,
)
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTITY_MAP,
    DOMAIN,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_BATTERY_DISCHARGE_HOURLY,
    ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY,
    ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE,
    ENTITY_KEY_GRID_IMPORT_HOURLY,
    ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL,
    ENTITY_KEY_SEED_BATTERY_GRID_CHARGE_SUM,
    ENTITY_KEY_SEED_BATTERY_GRID_DISCHARGE_SUM,
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL,
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL_WITHOUT_PV,
)
from ..devices import hub_device_info
from ..helpers.last_period_helper import LastPeriodMixin
from ..helpers.state_helper import read_float_state
from ..properties import hub_properties, pv_properties
from . import DATA_SENSOR_STATE

LOGGER = logging.getLogger(__name__)

# Node-RED's own `|| 2.3` fallback price (kr/kWh), carried over only to
# migrate an old restored value of the pre-2026-10-16 dict shape (see
# _price_from_restored() below) where the "real" key is missing --
# deliberately generous, so a migrated reading never under-counts what
# was spent. Not used anywhere else; the live calculation has its own
# "price unavailable -> skip this run" handling instead.
_PRICE_FALLBACK = 2.3

# The reduced electricity-tax rate (kr/kWh, incl. VAT) that applies above
# the full-rate threshold -- hardcoded, not user-configurable: Claus says
# it's always exactly this figure (2026-10-16), unlike the full rate
# (ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE), which does change and has no
# fixed value to hardcode.
_REDUCED_ELECTRICITY_TAX_RATE = 0.01

PwM_SAVINGS_DATA_ATTRIBUTES: list[str] = [
    "purchase_price_real",
    "purchase_price_real_without_pv",
    "battery_grid_charge_sum",
    "battery_grid_discharge_sum",
    "own_production_savings",
    "battery_charging_savings",
    "battery_charging_export",
]

# Issue #53: the period totals -- see module docstring. Period -> its id
# format (strftime, local time); the id changes exactly when the period
# rolls over.
SAVINGS_PERIODS: dict[str, str] = {
    "today": "%Y-%m-%d",
    "month": "%Y-%m",
    "year": "%Y",
}
# The two kinds of savings a period total exists for. The key prefix is
# the matching headline sensor's key.
_PRODUCTION = "own_production_savings"
_BATTERY = "battery_charging_savings"
# Issue #164: the income from the PV sent to the grid.
_EXPORT = "own_production_export"
# Issue #177: the profit on the battery's sale of grid energy.
_BATTERY_EXPORT = "battery_charging_export"
SAVINGS_PERIOD_KINDS: tuple[str, ...] = (_PRODUCTION, _BATTERY, _EXPORT, _BATTERY_EXPORT)
# Headline sensors without periods: the two savings added up (issue #98)
# and the two exports added up (issue #177).
_TOTAL_SAVINGS_KEY = "total_savings"
_TOTAL_EXPORT_KEY = "total_export"


def period_total_key(kind: str, period: str) -> str:
    """E.g. "battery_charging_savings_today" -- the sensor key, the
    savings_data attribute and the pwmngt.adjust_savings value."""
    return f"{kind}_{period}"


# Every period total pwmngt.adjust_savings may move -- key -> (kind, period).
ADJUSTABLE_SAVINGS_PERIODS: dict[str, tuple[str, str]] = {
    period_total_key(kind, period): (kind, period)
    for kind in SAVINGS_PERIOD_KINDS
    for period in SAVINGS_PERIODS
}

PwM_SAVINGS_DATA_SENSORS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="savings_data",
        name="Savings data",
        icon="mdi:cash-sync",
        # Diagnostic, like consumption_data.py/solar_data.py's own
        # attribute-only "_data" sensors this was modelled on (Claus,
        # 19-10-2026: it was the odd one out, showing up under "Sensors"
        # instead of "Diagnostic" on the device page).
        entity_category=EntityCategory.DIAGNOSTIC,
        # No device_class/native_unit_of_measurement (Claus, 2026-10-17,
        # fixing a bug from the very same day): a device_class forces HA
        # to require a NUMERIC state -- that's exactly why setting this
        # sensor's state to DATA_SENSOR_STATE ("Data", a plain string)
        # crashed entity setup ("has device class 'monetary' ... thus
        # indicating it has a numeric value; however, it has the non-
        # numeric value: 'Data'"). consumption_data.py/solar_data.py's
        # own attribute-only "_data" sensors, which this was modelled on,
        # have no device_class/unit either -- that's *why* "Data" works
        # for them, not a detail that happened to not matter.
    ),
]

# The two headline sensors -- real entities with their own History/
# Statistics graph and Energy-dashboard compatibility (device_class
# monetary + state_class total -- issue #84: Home Assistant allows no
# other state class with monetary and warns about total_increasing; no
# last_reset, the sums run from the installation), unlike PwM_SAVINGS_DATA_
# SENSORS above. Old: sensor.besparelse_egenproduktion /
# sensor.PV_batteri_ladning_besparelse.
PwM_SAVINGS_HEADLINE_SENSORS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="own_production_savings",
        name="Own production savings",
        icon="mdi:solar-power-variant",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
    SensorEntityDescription(
        key="battery_charging_savings",
        name="Battery charging savings",
        icon="mdi:battery-heart-variant",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
    # Issue #98 (Claus 2026-11-17): the two above added together -- only
    # the savings, the exports have Total export (issue #177).
    SensorEntityDescription(
        key=_TOTAL_SAVINGS_KEY,
        name="Total savings",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
    # Issue #164 (Claus 2026-12-02): what the PV sent to the grid earned.
    SensorEntityDescription(
        key="own_production_export",
        name="Own production export",
        icon="mdi:transmission-tower-export",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
    # Issue #177 (Claus 2026-12-03): what selling the battery's grid
    # energy earned, minus its share of the charge cost.
    SensorEntityDescription(
        key="battery_charging_export",
        name="Battery charging export",
        icon="mdi:battery-arrow-up-outline",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
    # Issue #177 (Claus 2026-12-03): the two exports added together.
    SensorEntityDescription(
        key=_TOTAL_EXPORT_KEY,
        name="Total export",
        icon="mdi:cash-plus",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    ),
]

_PERIOD_NAMES = {"today": "today", "month": "this month", "year": "this year"}
_KIND_NAMES = {
    _PRODUCTION: "Own production savings",
    _BATTERY: "Battery charging savings",
    _EXPORT: "Own production export",
    _BATTERY_EXPORT: "Battery charging export",
}
_KIND_ICONS = {
    _PRODUCTION: "mdi:solar-power-variant",
    _BATTERY: "mdi:battery-heart-variant",
    _EXPORT: "mdi:transmission-tower-export",
    _BATTERY_EXPORT: "mdi:battery-arrow-up-outline",
}

# Issue #53: the period totals, which may go down -- state_class "total"
# with last_reset at the period start (see PwMngtSavingsPeriodSensor).
PwM_SAVINGS_PERIOD_SENSORS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key=period_total_key(kind, period),
        name=f"{_KIND_NAMES[kind]} {_PERIOD_NAMES[period]}",
        icon=_KIND_ICONS[kind],
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
    )
    for kind in SAVINGS_PERIOD_KINDS
    for period in SAVINGS_PERIODS
]

# The electricity price itself never comes from a plain entity_map lookup
# any more -- see _read_real_price()'s use of hub_properties.
# electricity_price() (Claus, 2026-10-15: his own supplier surcharge has
# to be added on top of ENTITY_KEY_SPOT_ELECTRICITY_PRICE's raw value
# wherever money is calculated from it). It's also now the only price:
# "without_pv" no longer has its own price sensor (see module docstring,
# 2026-10-16) -- only the electricity-tax full rate still comes from an
# entity_map field.
_TAX_FULL_RATE_KEY = ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE

# entity_map key -> dotted ledger field, for the high-water-mark seed
# (see module docstring's "Reworked yet again" paragraph). Built in
# __init__, applied in _seed_ledger() against SavingsLedger's actual
# attribute names. own_production_savings/battery_charging_savings
# have no entry here any more (Claus, 2026-10-16) -- _seed_ledger()
# derives both from the four sums below instead of seeding them
# separately.
_SEED_SOURCE_KEYS: dict[str, str] = {
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL: "purchase.purchase_price_real",
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL_WITHOUT_PV: "purchase.purchase_price_real_without_pv",
    ENTITY_KEY_SEED_BATTERY_GRID_CHARGE_SUM: "battery.battery_grid_charge_sum",
    ENTITY_KEY_SEED_BATTERY_GRID_DISCHARGE_SUM: "battery.battery_grid_discharge_sum",
}

_PRICE_SHIFT_DELAY_SECONDS = 60
_ACCUMULATE_DELAY_SECONDS = 75

# A counter that drops below this fraction of its last value was reset
# (new meter/firmware); a smaller drop is noise, see read_counter_delta().
_COUNTER_RESET_FRACTION = 0.5
# Issue #241: the most the battery may have charged in an hour, as a share of
# its discharge, for the hour to count as a discharge only.
_MAX_CHARGED_SHARE = 0.1
# Issue #241: the discharge counters' own step -- how far one may be ahead of
# the battery's power in an hour.
_COUNTER_STEP_KWH = 0.1

# The four running totals pwmngt.adjust_savings may correct (issue #46) --
# service field value -> (ledger part, attribute).
ADJUSTABLE_SAVINGS_TOTALS: dict[str, tuple[str, str]] = {
    "purchase_price_real": ("purchase", "purchase_price_real"),
    "purchase_price_real_without_pv": ("purchase", "purchase_price_real_without_pv"),
    "battery_grid_charge_sum": ("battery", "battery_grid_charge_sum"),
    "battery_grid_discharge_sum": ("battery", "battery_grid_discharge_sum"),
    # Issue #164.
    "own_production_export": ("export", "own_production_export"),
    # Issue #177.
    "battery_charging_export": ("battery", "battery_charging_export"),
}


def signal_savings_update(entry_id: str) -> str:
    """Dispatcher signal PwMngtSavingsDataSensor sends after every +75 s
    run -- the headline sensors listen and update themselves. Payload: a
    dict, headline sensor key -> DKK (headline_values())."""
    return f"{DOMAIN}_{entry_id}_savings_update"


def signal_savings_periods(entry_id: str) -> str:
    """Dispatcher signal PwMngtSavingsDataSensor sends with the period
    totals (issue #53) -- the period sensors listen. Payload: (values,
    period_ids), both dicts: period total key -> DKK, period -> id."""
    return f"{DOMAIN}_{entry_id}_savings_periods"


def signal_savings_adjust(entry_id: str) -> str:
    """Dispatcher signal the pwmngt.adjust_savings action sends (issue
    #46) -- PwMngtSavingsDataSensor listens. Payload: (total, amount_dkk),
    total being a key of ADJUSTABLE_SAVINGS_TOTALS or (issue #53)
    ADJUSTABLE_SAVINGS_PERIODS."""
    return f"{DOMAIN}_{entry_id}_savings_adjust"


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


@dataclass
class PurchasePriceState:
    purchase_price_real: float = 0.0
    purchase_price_real_without_pv: float = 0.0
    own_production_savings: float = 0.0
    # Running cumulative of household_consumption (kWh) for the current
    # tax period (month or quarter -- see hub_properties.
    # billing_period_threshold_kwh()), used to find where in the full/
    # reduced tax tiers the hypothetical "all bought from grid" scenario
    # currently sits. Reset to 0 whenever tax_period_id changes (new
    # month/quarter started) -- see calculate_purchase_prices().
    tax_period_id: str | None = None
    tax_period_consumption_cum: float = 0.0


@dataclass
class BatteryGridBalanceState:
    battery_grid_charge_sum: float = 0.0
    battery_grid_discharge_sum: float = 0.0
    battery_charging_savings: float = 0.0
    grid_discharge_pct_prev: float | None = None
    # kWh of grid-share discharge cut off by last hour's clamp to the
    # actual discharge, carried into the next hour (Node-RED:
    # grid_afladning_rest_kwh) -- see calculate_battery_grid_balance().
    grid_discharge_rest_kwh: float = 0.0
    # Issue #76: last hour had neither grid-share discharge nor grid cells
    # left -- the rest gets one such hour, then it is dropped.
    grid_discharge_rest_idle: bool = False
    # Issue #241: battery_data's total_afladning_pct_cum at the last run.
    total_discharge_pct_prev: float | None = None
    # Issue #55: battery_data's grid_opladning_pct_cum at the last run.
    grid_charge_pct_prev: float | None = None
    # Issue #56: this run's booked grid charge and grid-share discharge
    # (kWh) -- read by calculate_purchase_prices() in the same hour, not
    # stored.
    hour_grid_charge_kwh: float = 0.0
    hour_discharge_from_grid_kwh: float = 0.0
    # Issue #64: the battery's grid power sold in its sale hours -- kWh
    # and revenue (kr, the sale price, issue #72), running totals for display.
    battery_sale_kwh: float = 0.0
    battery_sale_revenue: float = 0.0
    # Issue #164: the rest of what the battery sold -- PV -- kWh and
    # revenue, for display; the money is in ExportIncomeState.
    battery_sale_pv_kwh: float = 0.0
    battery_sale_pv_revenue: float = 0.0
    # This run's grid-share sale (kWh) -- read by calculate_export_income()
    # in the same hour, not stored.
    hour_sold_from_grid_kwh: float = 0.0
    # Issue #177: the grid energy in the battery -- kWh bought (losses
    # included) and what it cost, not yet used or sold. Its cost is
    # booked when the energy leaves the battery, at the pool's average
    # price: to battery_charging_savings when the house uses it, to
    # battery_charging_export when it is sold.
    grid_pool_kwh: float = 0.0
    grid_pool_cost: float = 0.0
    # Issue #177: kWh of grid energy the house used / sold since the pool
    # was last empty -- splits the losses left in the pool when it empties.
    pool_cycle_house_kwh: float = 0.0
    pool_cycle_sold_kwh: float = 0.0
    # Issue #177: the sale of the battery's grid energy minus its share of
    # the charge cost (DKK, since this counter came) -- may go down.
    # pwmngt.adjust_savings corrects this one only.
    battery_charging_export: float = 0.0
    # Issue #177: the same, as booked by the hourly runs only -- taken
    # out of battery_charging_savings (see battery_savings_real()), so an
    # adjustment of the export doesn't move the savings.
    battery_charging_export_booked: float = 0.0


@dataclass
class ExportIncomeState:
    """Issue #164: own_production_export -- DKK the PV sent to the grid
    earned since installation (may fall in an hour with a negative sale
    price)."""

    own_production_export: float = 0.0


@dataclass
class HourlyCounterState:
    """Bookkeeping for one raw, ever-increasing lifetime counter (one of
    the ENTITY_KEY_*_HOURLY fields or the house counter) -- what
    read_counter_delta() needs to tell a normal hour's rise from a counter reset or an
    entity_map repoint (Claus, 2026-10-16, see that function)."""

    last_entity_id: str | None = None
    last_raw_value: float | None = None


@dataclass
class HourlyCountersState:
    household_consumption: HourlyCounterState = field(default_factory=HourlyCounterState)
    grid_import: HourlyCounterState = field(default_factory=HourlyCounterState)
    battery_grid_charge: HourlyCounterState = field(default_factory=HourlyCounterState)
    battery_discharge: HourlyCounterState = field(default_factory=HourlyCounterState)
    # Issue #164: PwM PV's Energy export.
    grid_export: HourlyCounterState = field(default_factory=HourlyCounterState)
    # Issue #187: PwM PV's Tenants energy and Main meter energy import.
    tenants: HourlyCounterState = field(default_factory=HourlyCounterState)
    main_meter_import: HourlyCounterState = field(default_factory=HourlyCounterState)
    # Issue #241: PwM PV's Battery energy charged and discharged.
    battery_energy_charged: HourlyCounterState = field(default_factory=HourlyCounterState)
    battery_energy_discharged: HourlyCounterState = field(default_factory=HourlyCounterState)


@dataclass
class PeriodBaseline:
    """Issue #53: one period's start -- its id (SAVINGS_PERIODS format)
    and both real differences at that moment. None = not started yet."""

    period_id: str | None = None
    own_production_savings: float = 0.0
    battery_charging_savings: float = 0.0
    own_production_export: float = 0.0
    battery_charging_export: float = 0.0


def _new_period_baselines() -> dict[str, PeriodBaseline]:
    return {period: PeriodBaseline() for period in SAVINGS_PERIODS}


@dataclass
class SavingsLedger:
    purchase: PurchasePriceState = field(default_factory=PurchasePriceState)
    battery: BatteryGridBalanceState = field(default_factory=BatteryGridBalanceState)
    counters: HourlyCountersState = field(default_factory=HourlyCountersState)
    export: ExportIncomeState = field(default_factory=ExportIncomeState)
    # Plain floats, not PriceSnapshot, since 2026-10-16: there's only one
    # price left to delay by an hour (see module docstring) -- the
    # electricity tax split happens in calculate_purchase_prices() itself,
    # using that same hour's household_consumption, not a price read a
    # tier ahead of time.
    last_hour_price: float | None = None
    this_hour_price: float | None = None
    # Issue #164: the sale price (kr/kWh) of the hour just ended and of
    # this one, shifted like the prices above -- Stromligning's sale-price
    # sensors only carry today, so 23-24 would be gone at 00:01.
    last_hour_sale_price: float | None = None
    this_hour_sale_price: float | None = None
    # Issue #53: period -> its baseline (see roll_periods()).
    periods: dict[str, PeriodBaseline] = field(default_factory=_new_period_baselines)


def battery_savings_real(state: BatteryGridBalanceState) -> float:
    """The real difference behind Battery charging savings, before its
    high-water mark. Issue #177: the grid energy still in the battery
    (grid_pool_cost) isn't spent yet, and what the sales earned is in
    Battery charging export -- so a night's charge doesn't pull this down,
    and a charge that is sold doesn't stay here as a cost."""
    return (
        state.battery_grid_discharge_sum
        - state.battery_grid_charge_sum
        + state.grid_pool_cost
        - state.battery_charging_export_booked
    )


def real_savings(ledger: SavingsLedger) -> dict[str, float]:
    """Issue #53: the real differences behind the headline sensors,
    before their high-water mark -- free to go down."""
    return {
        _PRODUCTION: ledger.purchase.purchase_price_real_without_pv
        - ledger.purchase.purchase_price_real,
        _BATTERY: battery_savings_real(ledger.battery),
        _EXPORT: ledger.export.own_production_export,
        _BATTERY_EXPORT: ledger.battery.battery_charging_export,
    }


def period_ids(now: datetime) -> dict[str, str]:
    return {period: now.strftime(fmt) for period, fmt in SAVINGS_PERIODS.items()}


def roll_periods(ledger: SavingsLedger, now: datetime, only_unstarted: bool = False) -> None:
    """Issue #53: start every period whose id differs from now's -- its
    baseline becomes the current real differences, so its total starts at
    0. Called after the hourly booking (so the hour 23-24, booked at 00:01,
    still lands in the old day), and with only_unstarted at startup, so a
    restart just after midnight doesn't roll over before that booking."""
    current = real_savings(ledger)
    for period, new_id in period_ids(now).items():
        baseline = ledger.periods.setdefault(period, PeriodBaseline())
        if baseline.period_id == new_id:
            continue
        if only_unstarted and baseline.period_id is not None:
            continue
        baseline.period_id = new_id
        baseline.own_production_savings = round(current[_PRODUCTION], 2)
        baseline.battery_charging_savings = round(current[_BATTERY], 2)
        baseline.own_production_export = round(current[_EXPORT], 2)
        baseline.battery_charging_export = round(current[_BATTERY_EXPORT], 2)


def period_totals(ledger: SavingsLedger) -> dict[str, float]:
    """Issue #53: period total key -> DKK since that period started."""
    current = real_savings(ledger)
    return {
        period_total_key(kind, period): round(
            current[kind] - getattr(ledger.periods[period], kind), 2
        )
        + 0.0  # Turns round()'s -0.0 into 0.0.
        for kind in SAVINGS_PERIOD_KINDS
        for period in SAVINGS_PERIODS
        if period in ledger.periods
    }


def read_counter_delta(
    state: HourlyCounterState, entity_id: str | None, raw_value: float | None
) -> tuple[float | None, HourlyCounterState]:
    """This hour's delta (kWh) for one raw, ever-increasing lifetime
    counter, tolerating both a meter/firmware reset and an entity_map
    repoint (Claus, 2026-10-16): replacing hardware (e.g. a PV inverter)
    can make its lifetime counter jump to a much lower value, or make
    Claus repoint the wizard field at a brand new entity_id whose own
    counter starts low/at 0 -- either way, naively doing new - old would
    book a huge negative number into a running total that must never
    decrease. Pure -- testable on its own.

    - raw_value is None (entity unavailable/unmapped): nothing to read
      this hour -- (None, state unchanged), same as a missing reading
      anywhere else in this module.
    - No previous reading yet, or entity_id differs from last time (first
      run ever, or a repoint): nothing safe to diff against -- this
      hour's delta is 0, and raw_value becomes the new baseline. Costs
      one hour's data right at the swap, which is the safe trade-off:
      the alternative is guessing whether the new entity's current value
      is "since the reset" or "since always".
    - raw_value dropped below _COUNTER_RESET_FRACTION of last_raw_value
      on the SAME entity: a meter/firmware reset. Mirrors data/
      consumption_data.py's own accumulate() helper -- the new, lower
      reading is itself this period's accumulated amount since the
      reset, not negative consumption, so it becomes the delta directly.
    - A smaller drop is noise (issue #46): delta 0, and the baseline stays
      at the highest value seen, so the energy is counted once when the
      counter passes it again -- over time the sum equals the counter's
      real rise. On 2026-11-04-06 a counter jittering 597 -> 596.9 kWh
      was taken for a reset and booked 597 kWh into an hour, 18 times.
    - Otherwise: the normal case, delta = raw_value - last_raw_value.
    """
    if raw_value is None:
        return None, state
    if state.last_raw_value is None or state.last_entity_id != entity_id:
        return 0.0, HourlyCounterState(last_entity_id=entity_id, last_raw_value=raw_value)
    if raw_value < state.last_raw_value:
        if raw_value >= state.last_raw_value * _COUNTER_RESET_FRACTION:
            return 0.0, state
        delta = raw_value
    else:
        delta = raw_value - state.last_raw_value
    return delta, HourlyCounterState(last_entity_id=entity_id, last_raw_value=raw_value)


def shift_prices(ledger: SavingsLedger, new_price: float) -> SavingsLedger:
    """One run of Node-RED's "gem sidste times priser": "this hour"
    becomes "last hour", and new_price becomes the new "this hour".
    last_hour_price stays None only on the very first shift ever --
    matching Node-RED's own global.get() returning undefined before its
    first run."""
    ledger.last_hour_price = ledger.this_hour_price
    ledger.this_hour_price = new_price
    return ledger


def shift_sale_prices(ledger: SavingsLedger, new_price: float | None) -> SavingsLedger:
    """Issue #164: the same for the sale price -- None while there is none."""
    ledger.last_hour_sale_price = ledger.this_hour_sale_price
    ledger.this_hour_sale_price = new_price
    return ledger


def calculate_export_income(
    state: ExportIncomeState,
    export_kwh: float,
    sold_from_grid_kwh: float,
    sale_price: float,
) -> ExportIncomeState:
    """Issue #164 (Claus 2026-12-02): the hour's export (kWh) x its sale
    price -- PV sent straight to the grid (charging blocked, a full
    battery) and PV the battery sold alike. The battery's grid-share sale
    is in battery_charging_export (issue #177), so it is left out."""
    pv_kwh = max(export_kwh - sold_from_grid_kwh, 0.0)
    return ExportIncomeState(
        own_production_export=round(state.own_production_export + pv_kwh * sale_price, 2)
    )


def tax_period_id(now, billing_period_is_quarter: bool) -> str:
    """A string identifying the current tax period (calendar month or
    quarter, per select.<hub>_billing_period) -- changes exactly when
    calculate_purchase_prices() should reset tax_period_consumption_cum
    back to 0. "now" is a tz-aware datetime (dt_util.now()); kept as a
    plain argument (not read from HA here) so this stays pure/testable."""
    if billing_period_is_quarter:
        quarter = (now.month - 1) // 3 + 1
        return f"{now.year}-Q{quarter}"
    return f"{now.year}-{now.month:02d}"


def calculate_purchase_prices(
    state: PurchasePriceState,
    last_hour_real_price: float,
    household_consumption: float,
    grid_import: float,
    tax_full_rate: float,
    tax_reduced_enabled: bool,
    tax_threshold_kwh: float,
    current_tax_period_id: str,
    battery_grid_charge_kwh: float = 0.0,
    battery_discharge_from_grid_kwh: float = 0.0,
) -> PurchasePriceState:
    """One run of Node-RED's "Beregn indkøbspris med og uden PV". Pure --
    testable on its own. See module docstring for 2026-10-16's rework of
    purchase_price_real_without_pv (same commodity price as
    purchase_price_real, plus the electricity tax that hypothetical
    all-grid consumption would have incurred, split across the full/
    reduced tax tiers).

    DIFF from both Node-RED and this module's own first port (Claus,
    2026-10-16): purchase_price_real is now exactly grid_import * price,
    nothing added for battery_discharge. grid_import (his sensor.
    strom_indkob) is confirmed to already count ALL electricity bought
    from the grid, including whatever went into charging the battery --
    so a battery_discharge-weighted top-up on top of that was double-
    counting money already counted once, at the hour it was actually
    bought, and counting it again (at a different hour's price, no less)
    when it was later discharged from the battery. The money actually
    spent charging the battery from grid, and the arbitrage value of
    discharging it later, are already tracked correctly and separately in
    BatteryGridBalanceState/calculate_battery_grid_balance() below --
    that's a different question (battery arbitrage savings) from this
    one (total real spend vs. the hypothetical no-PV spend).

    DIFF again (issue #56, Claus 2026-11-08): a night's grid charge is not
    own production -- "Own production savings" fell by it (Rene,
    2026-11-08: -9.34 DKK in 02-06), because grid_import counts the
    charge too. Node-RED counted it twice instead: in strom_indkob when
    bought, and again as afladning x grid share. Now the two savings are
    kept apart: the house's real purchase is grid_import minus the hour's
    booked grid charge of the battery (calculate_battery_grid_balance(),
    after #55), plus the grid-share discharge -- grid power the house
    used via the battery, priced at the hour it was used, as Node-RED's
    second term. Own production is then what PV covered, directly or via
    the battery; buying cheap and using dear stays in
    battery_charging_savings."""
    house_grid_purchase = (
        max(0.0, grid_import - battery_grid_charge_kwh) + battery_discharge_from_grid_kwh
    )
    # Tax period rolled over (new month/quarter) since the last run --
    # start this period's cumulative back at 0.
    period_consumption_before = (
        state.tax_period_consumption_cum if state.tax_period_id == current_tax_period_id else 0.0
    )

    if tax_reduced_enabled:
        kwh_at_full_rate = max(
            0.0, min(household_consumption, tax_threshold_kwh - period_consumption_before)
        )
    else:
        # select.<hub>_electricity_tax is "Full" -- no reduced tier at
        # all, every kWh taxed at the full rate.
        kwh_at_full_rate = household_consumption
    kwh_at_reduced_rate = household_consumption - kwh_at_full_rate

    tax_cost = kwh_at_full_rate * tax_full_rate + kwh_at_reduced_rate * _REDUCED_ELECTRICITY_TAX_RATE

    purchase_price_real_without_pv = round(
        state.purchase_price_real_without_pv
        + household_consumption * last_hour_real_price
        + tax_cost,
        2,
    )
    purchase_price_real = round(
        state.purchase_price_real + house_grid_purchase * last_hour_real_price, 2
    )

    own_production_savings = state.own_production_savings
    if (purchase_price_real_without_pv - purchase_price_real) > own_production_savings:
        own_production_savings = round(purchase_price_real_without_pv - purchase_price_real, 2)

    return PurchasePriceState(
        purchase_price_real=purchase_price_real,
        purchase_price_real_without_pv=purchase_price_real_without_pv,
        own_production_savings=own_production_savings,
        tax_period_id=current_tax_period_id,
        tax_period_consumption_cum=period_consumption_before + household_consumption,
    )


def grid_bought_for_battery(
    battery_grid_charge: float, grid_import: float | None, household_consumption: float | None
) -> float:
    """Issue #56 (Claus 2026-11-09): the energy (kWh) the hour's grid charge
    actually cost -- what was bought from the grid on top of the house's
    own consumption, both from the same counters as the purchase prices.
    The inverter's own "charged from grid" counter can measure the
    battery side instead: a Kostal's left the charging loss (~9 %, Rene
    2026-11-09: 8.2 kWh counted, 9.0 kWh bought) in the house's purchase,
    so own production fell a little in every charge hour, and it lags the
    hour by up to an hour. A Growatt's counts the grid side already, so
    nothing changes there. The inverter's counter is used while either
    reading is missing. calculate_battery_grid_balance() still books it
    only in hours the battery rose from the grid (#55)."""
    if grid_import is None or household_consumption is None:
        return battery_grid_charge
    return max(grid_import - household_consumption, 0.0)


@dataclass
class DischargeHour:
    """Issue #241: what measured_grid_discharge() needs about the hour
    besides the discharge counter. None = not readable."""

    # battery_data's total_afladning_pct_cum, and what its ledger holds.
    total_discharge_pct_cum: float | None
    soc_grid: float | None
    soc_pv: float | None
    # The hour's rise (kWh) in PwM PV's Battery energy charged/discharged.
    charged_kwh: float | None
    discharged_kwh: float | None


def measured_grid_discharge(
    hour: DischargeHour,
    total_pct_prev: float | None,
    grid_pct_this_hour: float,
    battery_discharge: float,
) -> float | None:
    """Issue #241 (Claus 2027-01-01): the hour's grid-share discharge (kWh)
    from the measured discharge -- the SoC only tells how much of it was
    grid energy. None when the hour can't be measured: the caller then uses
    the SoC points x battery size, as Node-RED.

    The points alone booked too little, never too much: a point holds more
    than battery size / 100 on some batteries, and a Kostal's SoC stands
    still for an hour and then drops 10 points at once -- nothing was booked
    in the first hour, and the drop was cut off at the second's discharge.

    Only an hour the battery did nothing but discharge: in an hour it also
    charged, the discharge is partly that same energy on its way out again.
    Never more than the battery's own power measured (Claus's Growatt
    counter stood still one evening and rose 8.5 kWh in one hour the next
    morning, with the battery at rest). Pure."""
    if (
        total_pct_prev is None
        or hour.total_discharge_pct_cum is None
        or hour.charged_kwh is None
        or hour.discharged_kwh is None
        or hour.charged_kwh > hour.discharged_kwh * _MAX_CHARGED_SHARE
    ):
        return None
    points = hour.total_discharge_pct_cum - total_pct_prev
    if points > 0:
        share = min(grid_pct_this_hour / points, 1.0)
    elif points == 0:
        # The SoC stood still: what the battery holds.
        held = (hour.soc_grid or 0.0) + (hour.soc_pv or 0.0)
        if held <= 0:
            return None
        share = (hour.soc_grid or 0.0) / held
    else:
        return None
    return min(battery_discharge, hour.discharged_kwh + _COUNTER_STEP_KWH) * share


def calculate_battery_grid_balance(
    state: BatteryGridBalanceState,
    last_hour_real_price: float,
    battery_grid_charge: float,
    battery_discharge: float,
    grid_discharge_pct_cum: float,
    battery_size: float,
    grid_charge_pct_cum: float | None = None,
    sold_kwh: float = 0.0,
    sale_price: float | None = None,
    battery_holds_grid: bool | None = None,
    discharge_hour: DischargeHour | None = None,
) -> BatteryGridBalanceState:
    """One run of Node-RED's "Beregn balance på ladning af batteri fra
    grid". Pure -- testable on its own.

    battery_discharge (ENTITY_KEY_BATTERY_DISCHARGE_HOURLY) is ALL
    discharge from the battery -- the counter can't tell the house's part
    from a sale. Issue #64 (Claus 2026-11-09): in a sale hour the caller
    passes the kWh sold (the discharge beyond the house's consumption)
    and the hour's sale price (what a sold kWh earns, issue #72); that part of the grid-
    share discharge is valued at the sale price instead of the purchase
    price and kept out of the house's purchase (hour_discharge_from_grid_kwh
    is the house's part only). Issue #177 (Claus 2026-12-03): the sale, less
    its share of the charge cost, is battery_charging_export, not
    battery_charging_savings -- see book_grid_pool().

    DIFF (issue #55, Claus 2026-11-08): the hour's grid charge is only
    booked if battery_data saw the SoC rise from the grid in it
    (grid_charge_pct_cum, its grid_opladning_pct_cum, went up) -- then all
    of it, losses included, as Node-RED. Otherwise the inverter's own
    charge counter counted grid power that never reached the battery:
    e.g. the Growatt's standby covered from the grid in a hard hold
    (#48) -- 1.6 kWh on a dark day, all booked as a charge that no
    discharge ever earns back. The same rule for every inverter. Unknown
    (no previous reading, or battery_data without the attribute): booked
    as before.

    DIFF (issue #76, Claus 2026-11-13): the rest only follows grid energy.
    In an hour with no grid-share discharge and no grid cells left
    (battery_holds_grid False, battery_data's soc_grid 0) it is kept once
    -- a Kostal's discharge counter lags up to an hour (#62) -- and dropped
    in the next such hour: what is left then is the SoC counting more than
    the AC discharge (conversion loss), not grid power the house used. It
    used to wait for the battery's next discharge of any kind -- on
    2026-11-13 ~1 kWh of PV discharge at 11-13 was booked as grid energy
    (1.39 kr). None (unknown): as before.

    DIFF (issue #241, Claus 2027-01-01): in an hour the battery only
    discharged, the measured discharge is booked instead of SoC points x
    battery size -- see measured_grid_discharge(). The rest is then only
    what a lagging discharge counter still owes (#62)."""
    if (
        grid_charge_pct_cum is not None
        and state.grid_charge_pct_prev is not None
        and grid_charge_pct_cum <= state.grid_charge_pct_prev
    ):
        battery_grid_charge = 0.0

    kwh_per_percent_point = battery_size / 100 if battery_size else 0.0

    grid_discharge_pct_this_hour = 0.0
    if state.grid_discharge_pct_prev is not None:
        grid_discharge_pct_this_hour = max(
            0.0, grid_discharge_pct_cum - state.grid_discharge_pct_prev
        )

    # The SoC counter only moves in whole percentage points, so clamping
    # to the hour's actual discharge cuts off a part that really was
    # discharged -- carry it into the next hour instead of dropping it
    # (Claus, 2026-10-26). Capped at one percentage point, so the rest
    # can't grow without bound if the SoC counter systematically counts
    # more than the AC discharge (conversion losses).
    idle = grid_discharge_pct_this_hour <= 0 and battery_holds_grid is False
    rest_in = 0.0 if idle and state.grid_discharge_rest_idle else state.grid_discharge_rest_kwh
    potential_discharge_from_grid = (
        grid_discharge_pct_this_hour * kwh_per_percent_point + rest_in
    )
    battery_discharge_from_grid = min(potential_discharge_from_grid, battery_discharge)
    measured = (
        measured_grid_discharge(
            discharge_hour,
            state.total_discharge_pct_prev,
            grid_discharge_pct_this_hour,
            battery_discharge,
        )
        if discharge_hour is not None and not idle
        else None
    )
    if measured is not None:
        # Never less than the points give: the power counter misses what
        # happens while Home Assistant restarts.
        battery_discharge_from_grid = max(measured, battery_discharge_from_grid)
        # The earlier rest is in the measured discharge already.
        potential_discharge_from_grid = grid_discharge_pct_this_hour * kwh_per_percent_point
    grid_discharge_rest_kwh = min(
        max(potential_discharge_from_grid - battery_discharge_from_grid, 0.0),
        kwh_per_percent_point,
    )

    battery_grid_charge_sum = round(
        state.battery_grid_charge_sum + battery_grid_charge * last_hour_real_price, 2
    )
    # Issue #64: the part of the grid-share discharge that was sold.
    sold_from_grid = (
        min(max(sold_kwh, 0.0), battery_discharge_from_grid) if sale_price is not None else 0.0
    )
    sold_pv = max(sold_kwh - sold_from_grid, 0.0) if sale_price is not None else 0.0
    house_from_grid = battery_discharge_from_grid - sold_from_grid
    battery_grid_discharge_sum = round(
        state.battery_grid_discharge_sum
        + house_from_grid * last_hour_real_price
        + sold_from_grid * (sale_price or 0.0),
        2,
    )

    # Issue #177: the grid charge goes into the pool, and the grid-share
    # discharge takes its cost out at the pool's average price.
    pool = book_grid_pool(
        state,
        charged_kwh=battery_grid_charge,
        charge_cost=battery_grid_charge * last_hour_real_price,
        house_kwh=house_from_grid,
        sold_kwh=sold_from_grid,
        pool_empty=idle,
    )
    export_this_hour = sold_from_grid * (sale_price or 0.0) - pool.sold_cost

    result = BatteryGridBalanceState(
        battery_grid_charge_sum=battery_grid_charge_sum,
        battery_grid_discharge_sum=battery_grid_discharge_sum,
        battery_charging_savings=state.battery_charging_savings,
        grid_discharge_pct_prev=grid_discharge_pct_cum,
        grid_discharge_rest_kwh=grid_discharge_rest_kwh,
        grid_discharge_rest_idle=idle,
        total_discharge_pct_prev=(
            discharge_hour.total_discharge_pct_cum if discharge_hour is not None else None
        ),
        grid_charge_pct_prev=grid_charge_pct_cum,
        hour_grid_charge_kwh=battery_grid_charge,
        hour_discharge_from_grid_kwh=house_from_grid,
        battery_sale_kwh=round(state.battery_sale_kwh + sold_from_grid, 3),
        battery_sale_revenue=round(
            state.battery_sale_revenue + sold_from_grid * (sale_price or 0.0), 2
        ),
        # Issue #164: the rest of the sale was PV.
        battery_sale_pv_kwh=round(state.battery_sale_pv_kwh + sold_pv, 3),
        battery_sale_pv_revenue=round(
            state.battery_sale_pv_revenue + sold_pv * (sale_price or 0.0), 2
        ),
        hour_sold_from_grid_kwh=sold_from_grid,
        grid_pool_kwh=pool.pool_kwh,
        grid_pool_cost=pool.pool_cost,
        pool_cycle_house_kwh=pool.cycle_house_kwh,
        pool_cycle_sold_kwh=pool.cycle_sold_kwh,
        battery_charging_export=round(state.battery_charging_export + export_this_hour, 2),
        battery_charging_export_booked=round(
            state.battery_charging_export_booked + export_this_hour, 2
        ),
    )
    # High-water mark, as before -- issue #177: of the savings without the
    # pool and the export (battery_savings_real()).
    real = battery_savings_real(result)
    if real > result.battery_charging_savings:
        result.battery_charging_savings = round(real, 2)
    return result


@dataclass
class GridPoolBooking:
    """Issue #177: the pool after one hour, and the charge cost (DKK) the
    hour's sold grid energy took out of it (losses included)."""

    pool_kwh: float
    pool_cost: float
    cycle_house_kwh: float
    cycle_sold_kwh: float
    sold_cost: float


def book_grid_pool(
    state: BatteryGridBalanceState,
    charged_kwh: float,
    charge_cost: float,
    house_kwh: float,
    sold_kwh: float,
    pool_empty: bool,
) -> GridPoolBooking:
    """Issue #177 (Claus 2026-12-03): the battery's grid energy as a pool
    with one average price. The hour's grid charge (kWh bought, losses
    included, and its cost) goes in; the hour's grid-share discharge to the
    house and to a sale takes kWh x the average price out -- the sale's part
    is returned (sold_cost), the house's part stays in Battery charging
    savings (see battery_savings_real()). Which kWh was which can't be
    told, so every kWh carries the same price: the total is exact, the
    split between house and sale an average.

    The kWh bought are more than the kWh that come out (charge and
    discharge losses), so a cost is left when the battery has no grid
    energy any more (pool_empty -- an hour with no grid-share discharge and
    battery_data's soc_grid 0, the same hour #76 drops the rest in, so a
    Kostal's lagging discharge counter is booked first). That
    rest is the losses: split between house and sale by what each took
    since the pool was last empty, and the pool starts over. A
    discharge from an empty pool (energy charged before this counter came)
    takes no cost -- it was booked as a charge already. Pure."""
    pool_kwh = state.grid_pool_kwh + max(charged_kwh, 0.0)
    pool_cost = state.grid_pool_cost + max(charge_cost, 0.0)
    out_kwh = max(house_kwh, 0.0) + max(sold_kwh, 0.0)
    cycle_house = state.pool_cycle_house_kwh + max(house_kwh, 0.0)
    cycle_sold = state.pool_cycle_sold_kwh + max(sold_kwh, 0.0)

    sold_cost = 0.0
    if out_kwh > 0 and pool_kwh > 0:
        share = min(out_kwh / pool_kwh, 1.0)
        released = pool_cost * share
        sold_cost = released * max(sold_kwh, 0.0) / out_kwh
        pool_cost -= released
        pool_kwh = max(pool_kwh - out_kwh, 0.0)

    if pool_empty or pool_kwh <= 0:
        cycle_out = cycle_house + cycle_sold
        if pool_cost > 0 and cycle_out > 0:
            sold_cost += pool_cost * cycle_sold / cycle_out
        # No discharge since the pool filled: the rest stays in Battery
        # charging savings, where the charge was always booked.
        pool_kwh = pool_cost = cycle_house = cycle_sold = 0.0

    return GridPoolBooking(
        pool_kwh=round(pool_kwh, 4),
        pool_cost=round(pool_cost, 4),
        cycle_house_kwh=round(cycle_house, 4),
        cycle_sold_kwh=round(cycle_sold, 4),
        sold_cost=sold_cost,
    )


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


def _counter_from_restored(raw: dict[str, Any] | None) -> HourlyCounterState:
    """Builds one HourlyCounterState from restored state. Explicit
    field-by-field reads, not HourlyCounterState(**raw), so an unexpected
    key (e.g. from a future version of this module) is ignored instead of
    crashing restore."""
    if raw is None:
        return HourlyCounterState()
    return HourlyCounterState(
        last_entity_id=raw.get("last_entity_id"),
        last_raw_value=raw.get("last_raw_value"),
    )


def _price_from_restored(raw: Any) -> float | None:
    """Reads last_hour_price/this_hour_price back from restored state.
    Tolerates the dict shape ({"real": ..., "without_pv": ...}) a version
    of this module from before 2026-10-16 may have saved -- only "real"
    survives (see module docstring on why "without_pv" dropped its own
    price). A plain float is the current/new shape."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw.get("real", _PRICE_FALLBACK)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _sale_price_from_restored(raw: Any) -> float | None:
    """Issue #164 -- None when missing (stored before #164) or broken."""
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _periods_from_restored(raw: Any) -> dict[str, PeriodBaseline]:
    """Issue #53 -- missing (stored before 0.4.56) or broken: not started,
    roll_periods() starts it at 0."""
    periods = _new_period_baselines()
    if not isinstance(raw, dict):
        return periods
    for period in periods:
        item = raw.get(period)
        if not isinstance(item, dict) or not item.get("period_id"):
            continue
        try:
            periods[period] = PeriodBaseline(
                period_id=str(item["period_id"]),
                own_production_savings=float(item.get(_PRODUCTION) or 0.0),
                battery_charging_savings=float(item.get(_BATTERY) or 0.0),
                own_production_export=float(item.get(_EXPORT) or 0.0),
                battery_charging_export=float(item.get(_BATTERY_EXPORT) or 0.0),
            )
        except (TypeError, ValueError):
            continue
    return periods


@dataclass
class PwMngtSavingsStoredData(ExtraStoredData):
    """Everything PwMngtSavingsDataSensor restores across a restart --
    the full ledger. Unlike data/balance_data.py's sample history, this is
    never discarded for being "too old": a money total has no shelf life.
    """

    ledger: SavingsLedger

    def as_dict(self) -> dict[str, Any]:
        purchase = self.ledger.purchase
        battery = self.ledger.battery
        counters = self.ledger.counters
        return {
            "purchase": {
                "purchase_price_real": purchase.purchase_price_real,
                "purchase_price_real_without_pv": purchase.purchase_price_real_without_pv,
                "own_production_savings": purchase.own_production_savings,
                "tax_period_id": purchase.tax_period_id,
                "tax_period_consumption_cum": purchase.tax_period_consumption_cum,
            },
            "battery": {
                "battery_grid_charge_sum": battery.battery_grid_charge_sum,
                "battery_grid_discharge_sum": battery.battery_grid_discharge_sum,
                "battery_charging_savings": battery.battery_charging_savings,
                "grid_discharge_pct_prev": battery.grid_discharge_pct_prev,
                "grid_discharge_rest_kwh": battery.grid_discharge_rest_kwh,
                "grid_discharge_rest_idle": battery.grid_discharge_rest_idle,
                "total_discharge_pct_prev": battery.total_discharge_pct_prev,
                "grid_charge_pct_prev": battery.grid_charge_pct_prev,
                "battery_sale_kwh": battery.battery_sale_kwh,
                "battery_sale_revenue": battery.battery_sale_revenue,
                "battery_sale_pv_kwh": battery.battery_sale_pv_kwh,
                "battery_sale_pv_revenue": battery.battery_sale_pv_revenue,
                "grid_pool_kwh": battery.grid_pool_kwh,
                "grid_pool_cost": battery.grid_pool_cost,
                "pool_cycle_house_kwh": battery.pool_cycle_house_kwh,
                "pool_cycle_sold_kwh": battery.pool_cycle_sold_kwh,
                "battery_charging_export": battery.battery_charging_export,
                "battery_charging_export_booked": battery.battery_charging_export_booked,
            },
            "export": {"own_production_export": self.ledger.export.own_production_export},
            "counters": {
                "household_consumption": vars(counters.household_consumption),
                "grid_import": vars(counters.grid_import),
                "battery_grid_charge": vars(counters.battery_grid_charge),
                "battery_discharge": vars(counters.battery_discharge),
                "grid_export": vars(counters.grid_export),
                "tenants": vars(counters.tenants),
                "main_meter_import": vars(counters.main_meter_import),
                "battery_energy_charged": vars(counters.battery_energy_charged),
                "battery_energy_discharged": vars(counters.battery_energy_discharged),
            },
            "last_hour_price": self.ledger.last_hour_price,
            "this_hour_price": self.ledger.this_hour_price,
            "last_hour_sale_price": self.ledger.last_hour_sale_price,
            "this_hour_sale_price": self.ledger.this_hour_sale_price,
            "periods": {period: vars(baseline) for period, baseline in self.ledger.periods.items()},
        }

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> "PwMngtSavingsStoredData":
        purchase_raw = restored.get("purchase") or {}
        battery_raw = restored.get("battery") or {}
        counters_raw = restored.get("counters") or {}
        last_hour_raw = restored.get("last_hour_price")
        this_hour_raw = restored.get("this_hour_price")
        return cls(
            ledger=SavingsLedger(
                purchase=PurchasePriceState(
                    purchase_price_real=purchase_raw.get("purchase_price_real", 0.0),
                    purchase_price_real_without_pv=purchase_raw.get(
                        "purchase_price_real_without_pv", 0.0
                    ),
                    own_production_savings=purchase_raw.get("own_production_savings", 0.0),
                    tax_period_id=purchase_raw.get("tax_period_id"),
                    tax_period_consumption_cum=purchase_raw.get(
                        "tax_period_consumption_cum", 0.0
                    ),
                ),
                battery=BatteryGridBalanceState(
                    battery_grid_charge_sum=battery_raw.get("battery_grid_charge_sum", 0.0),
                    battery_grid_discharge_sum=battery_raw.get(
                        "battery_grid_discharge_sum", 0.0
                    ),
                    battery_charging_savings=battery_raw.get("battery_charging_savings", 0.0),
                    grid_discharge_pct_prev=battery_raw.get("grid_discharge_pct_prev"),
                    grid_discharge_rest_kwh=battery_raw.get("grid_discharge_rest_kwh", 0.0),
                    grid_discharge_rest_idle=bool(battery_raw.get("grid_discharge_rest_idle")),
                    total_discharge_pct_prev=battery_raw.get("total_discharge_pct_prev"),
                    grid_charge_pct_prev=battery_raw.get("grid_charge_pct_prev"),
                    battery_sale_kwh=float(battery_raw.get("battery_sale_kwh") or 0.0),
                    battery_sale_revenue=float(battery_raw.get("battery_sale_revenue") or 0.0),
                    battery_sale_pv_kwh=float(battery_raw.get("battery_sale_pv_kwh") or 0.0),
                    battery_sale_pv_revenue=float(
                        battery_raw.get("battery_sale_pv_revenue") or 0.0
                    ),
                    # Issue #177 -- missing (stored before 0.5.80): an empty
                    # pool and an export starting at 0.
                    grid_pool_kwh=float(battery_raw.get("grid_pool_kwh") or 0.0),
                    grid_pool_cost=float(battery_raw.get("grid_pool_cost") or 0.0),
                    pool_cycle_house_kwh=float(battery_raw.get("pool_cycle_house_kwh") or 0.0),
                    pool_cycle_sold_kwh=float(battery_raw.get("pool_cycle_sold_kwh") or 0.0),
                    battery_charging_export=float(
                        battery_raw.get("battery_charging_export") or 0.0
                    ),
                    battery_charging_export_booked=float(
                        battery_raw.get("battery_charging_export_booked") or 0.0
                    ),
                ),
                export=ExportIncomeState(
                    own_production_export=float(
                        (restored.get("export") or {}).get("own_production_export") or 0.0
                    )
                ),
                counters=HourlyCountersState(
                    household_consumption=_counter_from_restored(
                        counters_raw.get("household_consumption")
                    ),
                    grid_import=_counter_from_restored(counters_raw.get("grid_import")),
                    battery_grid_charge=_counter_from_restored(
                        counters_raw.get("battery_grid_charge")
                    ),
                    battery_discharge=_counter_from_restored(
                        counters_raw.get("battery_discharge")
                    ),
                    grid_export=_counter_from_restored(counters_raw.get("grid_export")),
                    tenants=_counter_from_restored(counters_raw.get("tenants")),
                    main_meter_import=_counter_from_restored(counters_raw.get("main_meter_import")),
                    battery_energy_charged=_counter_from_restored(
                        counters_raw.get("battery_energy_charged")
                    ),
                    battery_energy_discharged=_counter_from_restored(
                        counters_raw.get("battery_energy_discharged")
                    ),
                ),
                last_hour_price=_price_from_restored(last_hour_raw),
                this_hour_price=_price_from_restored(this_hour_raw),
                last_hour_sale_price=_sale_price_from_restored(restored.get("last_hour_sale_price")),
                this_hour_sale_price=_sale_price_from_restored(restored.get("this_hour_sale_price")),
                periods=_periods_from_restored(restored.get("periods")),
            )
        )


class PwMngtSavingsDataSensor(RestoreEntity, SensorEntity):
    """The Hub's savings_data sensor -- owns the whole ledger, runs the
    hourly price-shift and both accumulation functions, and dispatches the
    two headline numbers out to their own sensors (see
    signal_savings_update()). See the module docstring for the full
    trigger graph and the seeding mechanism."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = DATA_SENSOR_STATE
        self._attr_extra_state_attributes = {
            key: None for key in PwM_SAVINGS_DATA_ATTRIBUTES
        }
        self._entry = entry
        self._ledger = SavingsLedger()
        self._pending_shift: Any = None
        self._pending_accumulate: Any = None
        self._unsub_seed_watch: Any = None

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        # "real" is read via hub_properties.electricity_price() instead
        # (see _TAX_FULL_RATE_KEY's comment). _tax_full_rate_entity_id is
        # the only price-ish entity_map field left for this sensor.
        self._tax_full_rate_entity_id = entity_map.get(_TAX_FULL_RATE_KEY) or None
        # Issue #204: the house's own consumption behind the inverter's
        # meter -- the same counter the plans use, never the tenants
        # (added from the main meter below). A separate "household total"
        # field let a counter that already held the tenants be picked, and
        # they were then counted twice as own production.
        self._household_consumption_entity_id = (
            entity_map.get(ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL) or None
        )
        self._grid_import_entity_id = entity_map.get(ENTITY_KEY_GRID_IMPORT_HOURLY) or None
        self._battery_grid_charge_entity_id = (
            entity_map.get(ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY) or None
        )
        self._battery_discharge_entity_id = (
            entity_map.get(ENTITY_KEY_BATTERY_DISCHARGE_HOURLY) or None
        )
        # entity_map key -> seed sensor, for the seed fields that are set.
        self._seed_entity_ids = {
            key: entity_map[key] for key in _SEED_SOURCE_KEYS if entity_map.get(key)
        }

    @property
    def extra_restore_state_data(self) -> PwMngtSavingsStoredData:
        return PwMngtSavingsStoredData(ledger=self._ledger)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        restored = await self.async_get_last_extra_data()
        if restored is not None:
            self._ledger = PwMngtSavingsStoredData.from_dict(restored.as_dict()).ledger
        await self._apply_seed()
        self._remove_seed_fields(self._missing_seed_keys(), "entity not found")
        roll_periods(self._ledger, dt_util.now(), only_unstarted=True)
        self._watch_pending_seeds()

        self.async_on_remove(
            event.async_track_time_change(
                self.hass, self._handle_hourly_trigger, minute=0, second=0
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_savings_adjust(self._entry.entry_id), self._handle_adjust
            )
        )
        self._write_state()
        self._dispatch_headline_values()

    async def async_will_remove_from_hass(self) -> None:
        if self._pending_shift is not None:
            self._pending_shift()
            self._pending_shift = None
        if self._pending_accumulate is not None:
            self._pending_accumulate()
            self._pending_accumulate = None
        await super().async_will_remove_from_hass()

    def _seed_ledger(self) -> list[str]:
        """High-water-mark seed, re-applied on every async_added_to_hass
        (not just the first run ever -- Claus, 2026-10-16, see module
        docstring's "Reworked yet again" paragraph). Each of the 4 seed
        fields only ever pulls its ledger field UP, never down: if the
        seed sensor's current value is lower than what the ledger
        already holds (the normal case once PwMngt has been tracking for
        a while, or after options were reloaded for an unrelated reason),
        it's silently ignored. If it's higher -- a genuine first-time
        seed, or Claus fixing a wrongly-pointed historical sensor and
        re-running the wizard -- it's taken. Either way, running this on
        every reload instead of gating it on "no restored state yet"
        means pointing the wizard's seed fields at a historical sensor
        always has an effect, instead of silently doing nothing once the
        entity has ever been restored once before (the bug this fixed).

        Returns the entity_map keys whose seed sensor was read -- used
        once, issue #91 (see _remove_seed_fields())."""
        used: list[str] = []
        before = real_savings(self._ledger)
        for key, entity_id in self._seed_entity_ids.items():
            value = self._seed_value(entity_id)
            if value is None:
                continue
            used.append(key)
            field_path = _SEED_SOURCE_KEYS[key]
            owner_name, attr_name = field_path.split(".", 1)
            owner = getattr(self._ledger, owner_name)
            current = getattr(owner, attr_name)
            if current is not None and value <= current:
                continue
            setattr(owner, attr_name, value)
            LOGGER.info(
                "PwMngt: seeded savings_data's '%s' from '%s' (%.2f DKK)",
                field_path,
                entity_id,
                value,
            )

        # own_production_savings/battery_charging_savings have no seed
        # field of their own (Claus, 2026-10-16) -- derive both from
        # whatever the four sums above now hold, same formula
        # calculate_purchase_prices()/calculate_battery_grid_balance() use
        # every hour. Same high-water-mark rule as above: only raised,
        # never lowered, including against their own already-stored
        # value -- this runs on every reload now, not just once, so it
        # must not undo an hourly high-water mark set since the last
        # reload just because this run's raw diff happens to be smaller.
        self._raise_headline_values()
        self._shift_started_periods(before)
        return used

    def _shift_started_periods(self, before: dict[str, float]) -> None:
        """A seed is history, not savings made in the current day/month/
        year: move the started periods' baselines by the seed's jump, so
        their totals stay put. Periods not started yet (first run) are
        started after the seed by roll_periods()."""
        after = real_savings(self._ledger)
        for baseline in self._ledger.periods.values():
            if baseline.period_id is None:
                continue
            for kind in SAVINGS_PERIOD_KINDS:
                jump = after[kind] - before[kind]
                if jump:
                    setattr(baseline, kind, round(getattr(baseline, kind) + jump, 2))

    async def _apply_seed(self) -> bool:
        """Seed from the seed sensors that have a value and remove their
        fields (issue #91). Returns whether any was used."""
        used_seed_keys = self._seed_ledger()
        if not used_seed_keys:
            return False
        # Save the seeded sums before the fields go, so a crash can't
        # lose both.
        await async_get_restore_state(self.hass).async_dump_states()
        self._remove_seed_fields(used_seed_keys, "used once")
        return True

    def _missing_seed_keys(self) -> list[str]:
        """Seed fields whose entity exists neither as a state nor in the
        entity registry -- deleted, so it will never get a value."""
        registry = er.async_get(self.hass)
        return [
            key
            for key, entity_id in self._seed_entity_ids.items()
            if self.hass.states.get(entity_id) is None
            and registry.async_get(entity_id) is None
        ]

    def _watch_pending_seeds(self) -> None:
        """Issue #91: a seed sensor without a value at startup (Node-RED
        not connected yet) is used the first time it gets one."""
        if not self._seed_entity_ids:
            return
        self._unsub_seed_watch = event.async_track_state_change_event(
            self.hass, list(self._seed_entity_ids.values()), self._handle_seed_state
        )
        self.async_on_remove(self._stop_seed_watch)

    @callback
    def _stop_seed_watch(self) -> None:
        if self._unsub_seed_watch is not None:
            self._unsub_seed_watch()
            self._unsub_seed_watch = None

    @callback
    def _handle_seed_state(self, _event: Any) -> None:
        self.hass.async_create_task(self._async_late_seed())

    async def _async_late_seed(self) -> None:
        if not await self._apply_seed():
            return
        if not self._seed_entity_ids:
            self._stop_seed_watch()
        self._write_state()
        self._dispatch_headline_values()

    def _remove_seed_fields(self, keys: list[str], reason: str) -> None:
        """Issue #91: take used seed fields out of the config entry's
        options, so they aren't applied again. PwMngt has no options
        update listener, so this doesn't reload anything."""
        if not keys:
            return
        options = dict(self._entry.options)
        entity_map = dict(options.get(CONF_ENTITY_MAP, {}))
        for key in keys:
            entity_map.pop(key, None)
            self._seed_entity_ids.pop(key, None)
        options[CONF_ENTITY_MAP] = entity_map
        self.hass.config_entries.async_update_entry(self._entry, options=options)
        LOGGER.info(
            "PwMngt: savings seed field(s) %s cleared (%s)", ", ".join(keys), reason
        )

    def _raise_headline_values(self) -> None:
        """Raise own_production_savings/battery_charging_savings to the
        four sums' current differences -- never lowered: the headline
        sums only ever grow (the period totals may fall, issue #53)."""
        purchase = self._ledger.purchase
        derived_production_savings = max(
            0.0, purchase.purchase_price_real_without_pv - purchase.purchase_price_real
        )
        if derived_production_savings > purchase.own_production_savings:
            purchase.own_production_savings = round(derived_production_savings, 2)

        battery = self._ledger.battery
        derived_charging_savings = max(0.0, battery_savings_real(battery))
        if derived_charging_savings > battery.battery_charging_savings:
            battery.battery_charging_savings = round(derived_charging_savings, 2)

    def _seed_value(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        return read_float_state(self.hass.states.get(entity_id))

    # -- triggers ----------------------------------------------------------

    @callback
    def _handle_adjust(self, total: str, amount: float) -> None:
        """pwmngt.adjust_savings (issue #46): add amount (DKK, negative
        to subtract) to one of the four running totals, to correct data a
        wrongly mapped counter booked. Issue #53: or to one of the period
        totals, by moving that period's baseline the other way."""
        if total in ADJUSTABLE_SAVINGS_PERIODS:
            kind, period = ADJUSTABLE_SAVINGS_PERIODS[total]
            baseline = self._ledger.periods[period]
            before = period_totals(self._ledger)[total]
            setattr(baseline, kind, round(getattr(baseline, kind) - amount, 2))
            LOGGER.warning(
                "PwMngt: savings period total '%s' adjusted by %.2f DKK (%.2f -> %.2f)",
                total,
                amount,
                before,
                period_totals(self._ledger)[total],
            )
            self._write_state()
            return
        part_name, attr_name = ADJUSTABLE_SAVINGS_TOTALS[total]
        part = getattr(self._ledger, part_name)
        before = getattr(part, attr_name)
        setattr(part, attr_name, round(before + amount, 2))
        LOGGER.warning(
            "PwMngt: savings total '%s' adjusted by %.2f DKK (%.2f -> %.2f)",
            total,
            amount,
            before,
            getattr(part, attr_name),
        )
        self._raise_headline_values()
        self._write_state()
        self._dispatch_headline_values()

    @callback
    def _handle_hourly_trigger(self, _now=None) -> None:
        self._pending_shift = event.async_call_later(
            self.hass, _PRICE_SHIFT_DELAY_SECONDS, self._handle_price_shift
        )
        self._pending_accumulate = event.async_call_later(
            self.hass, _ACCUMULATE_DELAY_SECONDS, self._handle_accumulate
        )

    @callback
    def _handle_price_shift(self, _now=None) -> None:
        self._pending_shift = None
        # Issue #164: the sale price is shifted on its own -- it does not
        # wait for the purchase price.
        sale_price, _source = hub_properties.sale_price_now(self.hass, dt_util.now())
        self._ledger = shift_sale_prices(self._ledger, sale_price)
        new_price = self._read_real_price()
        if new_price is None:
            self._write_state()
            return
        self._ledger = shift_prices(self._ledger, new_price)
        self._write_state()

    @callback
    def _handle_accumulate(self, _now=None) -> None:
        self._pending_accumulate = None
        last_hour_real_price = self._ledger.last_hour_price
        if last_hour_real_price is None:
            self._book_export(0.0)
            # No shift has ever completed yet (fresh install, or this is
            # the very first hourly cycle since startup) -- nothing to
            # price this hour's energy at. Node-RED: global.get() returns
            # undefined here too before its own first run.
            self._roll_periods_and_write()
            return

        # Issue #63: each pair of counters moves its baselines only when
        # the pair is booked. With one of them missing (e.g. unavailable
        # for a while after a restart), both keep their baselines, so the
        # next hour books both hours of both -- otherwise the missing
        # one's partner lost its hour (2026-11-09: an hour's grid purchase
        # never booked, own production 11 kr too high).
        counters = self._ledger.counters
        household_consumption, household_state = self._read_counter(
            self._household_consumption_entity_id, counters.household_consumption
        )
        grid_import, grid_import_state = self._read_counter(
            self._grid_import_entity_id, counters.grid_import
        )
        purchase_ready = household_consumption is not None and grid_import is not None
        # Issue #204: a new baseline on the house counter (first run, or the
        # field moved to another counter) books 0 kWh of consumption while
        # the grid import books its full hour -- that hour would look like
        # a loss. Move the baselines, but book the hour's purchase as
        # nothing on either side.
        household_fresh = (
            counters.household_consumption.last_raw_value is None
            or counters.household_consumption.last_entity_id
            != household_state.last_entity_id
        )
        # Issue #187: tenants behind the main meter -- the purchase is the
        # main meter's, the consumption the house's plus the tenants', and
        # what the inverter sends to the tenants isn't export. None without
        # Main meter power; with it, both must be readable to book.
        tenants = self._read_tenants_counters()
        if tenants is not None and (tenants[0] is None or tenants[1] is None):
            purchase_ready = False
        tenants_kwh = 0.0
        if purchase_ready:
            counters.household_consumption = household_state
            counters.grid_import = grid_import_state
            if tenants is not None:
                fresh = tenants[4]
                counters.tenants, counters.main_meter_import = tenants[2], tenants[3]
                if fresh:
                    # A new baseline books 0 kWh: this hour as before.
                    tenants = None
                else:
                    tenants_kwh = max(tenants[0], 0.0)
        # With tenants, the purchase is the main meter's and the consumption
        # the house's plus the tenants'. The grid charge below must use the
        # same pair: the house counter alone left the tenants' kWh in
        # "bought for the battery", and so out of the purchase -- own
        # production rose by the tenants' use in every grid charge hour
        # (Claus 2026-12-17, ~1.7 kr/h).
        purchase_consumption, purchase_import = household_consumption, grid_import
        if tenants is not None and purchase_ready:
            purchase_consumption = household_consumption + tenants_kwh
            purchase_import = tenants[1]
        battery_grid_charge, battery_grid_charge_state = self._read_counter(
            self._battery_grid_charge_entity_id, counters.battery_grid_charge
        )
        battery_discharge, battery_discharge_state = self._read_counter(
            self._battery_discharge_entity_id, counters.battery_discharge
        )
        battery_ready = battery_grid_charge is not None and battery_discharge is not None
        if battery_ready:
            counters.battery_grid_charge = battery_grid_charge_state
            counters.battery_discharge = battery_discharge_state
        grid_discharge_pct_cum = self._read_battery_data("grid_afladning_pct_cum") or 0.0
        battery_size = self._read_battery_size()

        # Issue #56: the battery first -- the purchase run takes the house's
        # grid purchase net of this hour's battery charge and discharge.
        battery_hour = (0.0, 0.0)
        sold_from_grid = 0.0
        if battery_ready:
            discharge_hour = self._read_discharge_hour()
            self._ledger.battery = calculate_battery_grid_balance(
                self._ledger.battery,
                last_hour_real_price,
                grid_bought_for_battery(
                    battery_grid_charge,
                    purchase_import,
                    None if household_fresh else purchase_consumption,
                ),
                battery_discharge,
                grid_discharge_pct_cum,
                battery_size,
                self._read_grid_charge_pct_cum(),
                *self._read_last_hour_sale(),
                battery_holds_grid=self._read_battery_holds_grid(),
                discharge_hour=discharge_hour,
            )
            battery_hour = (
                self._ledger.battery.hour_grid_charge_kwh,
                self._ledger.battery.hour_discharge_from_grid_kwh,
            )
            sold_from_grid = self._ledger.battery.hour_sold_from_grid_kwh
        else:
            LOGGER.debug(
                "PwMngt: savings_data skipping this hour's battery-grid-"
                "balance run -- a required hourly reading is missing"
            )

        if purchase_ready and household_fresh:
            LOGGER.info(
                "PwMngt: savings_data -- new baseline for the house consumption "
                "counter, this hour's purchase isn't booked"
            )
        elif purchase_ready:
            tax_full_rate = self._read_tax_full_rate()
            tax_reduced_enabled = hub_properties.electricity_tax_reduced_enabled(
                self.hass, self._entry
            )
            tax_threshold_kwh = hub_properties.billing_period_threshold_kwh(
                self.hass, self._entry
            )
            current_tax_period_id = self._current_tax_period_id()
            self._ledger.purchase = calculate_purchase_prices(
                self._ledger.purchase,
                last_hour_real_price,
                purchase_consumption,
                purchase_import,
                tax_full_rate,
                tax_reduced_enabled,
                tax_threshold_kwh,
                current_tax_period_id,
                *battery_hour,
            )
        else:
            LOGGER.debug(
                "PwMngt: savings_data skipping this hour's purchase-price "
                "run -- a required hourly reading is missing"
            )

        self._book_export(sold_from_grid, tenants_kwh)

        # Issue #53: after the booking, so the hour just booked counts in
        # the period it belongs to.
        self._roll_periods_and_write()
        self._dispatch_headline_values()

    def _book_export(self, sold_from_grid: float, tenants_kwh: float = 0.0) -> None:
        """Issue #164: the hour's export at the hour's sale price. Without
        a sale price the counter keeps its baseline, so the hour is booked
        with the next one that has a price. Issue #187: what the inverter
        sent out went to the tenants first (tenants_kwh) -- only the rest
        reached the grid; the tenants' part is in the purchase run at the
        purchase price instead."""
        price = self._ledger.last_hour_sale_price
        if price is None:
            return
        export_kwh, export_state = self._read_counter(
            self._grid_export_entity_id(), self._ledger.counters.grid_export
        )
        if export_kwh is None:
            return
        self._ledger.counters.grid_export = export_state
        self._ledger.export = calculate_export_income(
            self._ledger.export, max(export_kwh - tenants_kwh, 0.0), sold_from_grid, price
        )

    def _read_tenants_counters(
        self,
    ) -> tuple[float | None, float | None, HourlyCounterState, HourlyCounterState, bool] | None:
        """Issue #187: (tenants kWh, main meter import kWh, both new counter
        states, and whether either got a new baseline -- then its 0 kWh
        isn't the hour's) -- None without Main meter power."""
        if not self._entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER):
            return None
        registry = er.async_get(self.hass)
        counters = self._ledger.counters
        tenants_kwh, tenants_state = self._read_counter(
            registry.async_get_entity_id("sensor", DOMAIN, f"{self._entry.entry_id}_pv_tenants_energy"),
            counters.tenants,
        )
        main_kwh, main_state = self._read_counter(
            registry.async_get_entity_id(
                "sensor", DOMAIN, f"{self._entry.entry_id}_pv_main_meter_energy_import"
            ),
            counters.main_meter_import,
        )
        fresh = (
            counters.tenants.last_raw_value is None
            or counters.main_meter_import.last_raw_value is None
            or tenants_state.last_entity_id != counters.tenants.last_entity_id
            or main_state.last_entity_id != counters.main_meter_import.last_entity_id
        )
        return tenants_kwh, main_kwh, tenants_state, main_state, fresh

    def _grid_export_entity_id(self) -> str | None:
        """Issue #164: PwM PV's Energy export (sensor.py), found by its
        unique_id -- never by entity_id."""
        return er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self._entry.entry_id}_pv_energy_export"
        )

    def _roll_periods_and_write(self) -> None:
        """Issue #53: when a period is about to roll over, first write its
        final total -- with the hour just booked (23-24 at 00:01) -- so the
        period sensors show it and Home Assistant's statistics count it
        before last_reset moves. Otherwise that hour only reached the
        month/year totals (seen on Claus's HA, 2026-11-08)."""
        now = dt_util.now()
        if any(
            self._ledger.periods.get(period, PeriodBaseline()).period_id != period_id
            for period, period_id in period_ids(now).items()
        ):
            self._write_state()
            roll_periods(self._ledger, now)
        self._write_state()

    # -- reads ---------------------------------------------------------------

    def _read_real_price(self) -> float | None:
        real = hub_properties.electricity_price(self.hass, self._entry)
        return round(real, 2) if real is not None else None

    def _read_tax_full_rate(self) -> float:
        """The full electricity-tax rate (kr/kWh), from Claus's own
        entity_map field -- falls back to the reduced rate when
        unmapped/unavailable, same "don't invent a tax rate higher than
        reality" reasoning as elsewhere, and matching today's actual law
        (no full-rate tier currently in effect -- see module docstring)."""
        value = self._read_price(self._tax_full_rate_entity_id)
        return value if value is not None else _REDUCED_ELECTRICITY_TAX_RATE

    def _current_tax_period_id(self) -> str:
        is_quarter = hub_properties.billing_period_is_quarter(self.hass, self._entry)
        return tax_period_id(dt_util.now(), is_quarter)

    def _read_price(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        value = read_float_state(self.hass.states.get(entity_id))
        return round(value, 2) if value is not None else None

    def _read_counter(
        self, entity_id: str | None, state: HourlyCounterState
    ) -> tuple[float | None, HourlyCounterState]:
        """This hour's delta (kWh) for one of the ENTITY_KEY_*_HOURLY counters or
        the house counter, read from the entity's live .state -- a raw, ever-
        increasing lifetime counter (Claus's own Utility Meter helpers
        were dropped 2026-10-16 in favour of this, so a hardware swap,
        e.g. a new PV inverter, doesn't need a new helper set up too).
        See read_counter_delta() for the reset/entity-swap handling."""
        raw_value = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        return read_counter_delta(state, entity_id, raw_value)

    def _read_battery_data(self, attribute: str) -> float | None:
        """One number from battery_data's attributes -- None while it isn't
        there."""
        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        return _read_float_attribute(state, attribute) if state else None

    def _read_discharge_hour(self) -> DischargeHour:
        """Issue #241: the hour's DischargeHour. Moves the two energy
        counters' baselines. A counter's new baseline (first run) isn't the
        hour's 0 kWh -- None."""
        registry = er.async_get(self.hass)
        counters = self._ledger.counters

        def rise(key: str) -> float | None:
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{self._entry.entry_id}_pv_{key}"
            )
            previous: HourlyCounterState = getattr(counters, key)
            kwh, new_state = self._read_counter(entity_id, previous)
            setattr(counters, key, new_state)
            fresh = previous.last_raw_value is None or previous.last_entity_id != entity_id
            return None if fresh else kwh

        return DischargeHour(
            total_discharge_pct_cum=self._read_battery_data("total_afladning_pct_cum"),
            soc_grid=self._read_battery_data("soc_grid"),
            soc_pv=self._read_battery_data("soc_pv"),
            charged_kwh=rise("battery_energy_charged"),
            discharged_kwh=rise("battery_energy_discharged"),
        )

    def _read_last_hour_sale(self) -> tuple[float, float | None]:
        """Issue #64: (kWh sold, sale price) for the hour just ended --
        battery_data's own meter of the export while it sold (sale_kwh) --
        or (0, None). Not the discharge minus the house's consumption: the
        house buys from the grid in the rest of the sale hour, which hid a
        whole sale on 2026-11-10."""
        last = dt_util.now() - timedelta(hours=1)
        if last.date() != dt_util.now().date():
            return 0.0, None
        entity_id = pv_properties.battery_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        sold = state.attributes.get("sale_kwh") if state is not None else None
        try:
            kwh = float((sold or {}).get(str(last.hour)) or 0.0)
        except (AttributeError, TypeError, ValueError):
            return 0.0, None
        if kwh <= 0:
            return 0.0, None
        # Issue #72: what a sold kWh earned that hour.
        price = hub_properties.sale_prices_today(self.hass, last.strftime("%Y-%m-%d")).get(last.hour)
        if price is None:
            return 0.0, None
        return kwh, price

    def _read_grid_charge_pct_cum(self) -> float | None:
        """Issue #55: battery_data's grid_opladning_pct_cum."""
        return self._read_battery_data("grid_opladning_pct_cum")

    def _read_battery_holds_grid(self) -> bool | None:
        """Issue #76: whether battery_data's ledger still holds grid energy
        (soc_grid > 0) -- None while it isn't there."""
        value = self._read_battery_data("soc_grid")
        return None if value is None else value > 0

    def _read_battery_size(self) -> float:
        entity_id = pv_properties.battery_size_entity_id(self.hass, self._entry)
        value = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        return value if value is not None else 0.0

    # -- output ----------------------------------------------------------

    def _write_state(self) -> None:
        purchase = self._ledger.purchase
        battery = self._ledger.battery
        # Attribute-only "_data" sensor (Claus, 2026-10-16): no single
        # number here is more "the" state than another -- purchase_price_
        # real was being shown as native_value before, but that's just
        # one of several running totals, picked somewhat arbitrarily, not
        # a natural single value the way balance_data's 30-second balance
        # is. Matches consumption_data.py/solar_data.py's own pattern
        # instead: state is the constant DATA_SENSOR_STATE marker, the
        # real values all live in the attributes below.
        self._attr_native_value = DATA_SENSOR_STATE
        self._attr_extra_state_attributes = {
            "purchase_price_real": purchase.purchase_price_real,
            "purchase_price_real_without_pv": purchase.purchase_price_real_without_pv,
            "battery_grid_charge_sum": battery.battery_grid_charge_sum,
            "battery_grid_discharge_sum": battery.battery_grid_discharge_sum,
            # Added (Claus, 2026-10-16) so PwMngtSavingsHeadlineSensor can
            # read the live value straight off this sibling entity's own
            # state at startup, instead of relying only on the one-shot
            # dispatcher signal below, which it's too late to catch (see
            # that class's own async_added_to_hass()).
            "own_production_savings": purchase.own_production_savings,
            "battery_charging_savings": battery.battery_charging_savings,
            # Issue #64: the battery's sales, in all.
            "battery_sale_kwh": round(battery.battery_sale_kwh, 2),
            "battery_sale_revenue": battery.battery_sale_revenue,
            # Issue #164: the PV the battery sold, and all PV sent to the
            # grid (read by the headline sensors at startup, as above).
            "battery_sale_pv_kwh": round(battery.battery_sale_pv_kwh, 2),
            "battery_sale_pv_revenue": battery.battery_sale_pv_revenue,
            "own_production_export": self._ledger.export.own_production_export,
            # Issue #177: the battery's grid energy not used or sold yet
            # (its average price is what the next kWh out costs), and the
            # export of it.
            "grid_pool_kwh": round(battery.grid_pool_kwh, 2),
            "grid_pool_cost": round(battery.grid_pool_cost, 2),
            "grid_pool_price": (
                round(battery.grid_pool_cost / battery.grid_pool_kwh, 4)
                if battery.grid_pool_kwh > 0
                else None
            ),
            "battery_charging_export": battery.battery_charging_export,
        }
        # Issue #53: the period totals and each period's id.
        totals = period_totals(self._ledger)
        ids = {period: baseline.period_id for period, baseline in self._ledger.periods.items()}
        self._attr_extra_state_attributes.update(totals)
        self._attr_extra_state_attributes["period_ids"] = ids
        self.async_write_ha_state()
        async_dispatcher_send(
            self.hass, signal_savings_periods(self._entry.entry_id), totals, ids
        )

    def _dispatch_headline_values(self) -> None:
        async_dispatcher_send(
            self.hass,
            signal_savings_update(self._entry.entry_id),
            headline_values(
                self._ledger.purchase.own_production_savings,
                self._ledger.battery.battery_charging_savings,
                self._ledger.export.own_production_export,
                self._ledger.battery.battery_charging_export,
            ),
        )


def _read_float_attribute(state: State, attribute: str) -> float | None:
    value = state.attributes.get(attribute)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _savings_data_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the "Savings data" sensor (PwM_SAVINGS_DATA_SENSORS'
    one entry, key "savings_data") for this config entry -- same entity-
    registry-by-unique_id lookup as hub_properties._hub_entity_id, kept
    local here since it's only ever needed by PwMngtSavingsHeadlineSensor
    below."""
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_savings_data"
    )


def headline_values(
    own_production_savings: float,
    battery_charging_savings: float,
    own_production_export: float,
    battery_charging_export: float,
) -> dict[str, float]:
    """Headline sensor key -> DKK. Issue #98: Total savings is the two
    savings together; issue #177 (Claus 2026-12-03): Total export is the
    two exports together."""
    return {
        _PRODUCTION: own_production_savings,
        _BATTERY: battery_charging_savings,
        _EXPORT: own_production_export,
        _BATTERY_EXPORT: battery_charging_export,
        _TOTAL_SAVINGS_KEY: round(own_production_savings + battery_charging_savings, 2),
        _TOTAL_EXPORT_KEY: round(own_production_export + battery_charging_export, 2),
    }


class PwMngtSavingsHeadlineSensor(RestoreEntity, SensorEntity):
    """One of the standalone, graphable savings sensors -- see
    PwM_SAVINGS_HEADLINE_SENSORS; its key is its key in headline_values().
    Restores its own last shown value directly (not via PwMngtSavingsData
    Sensor's ledger) so it has something to show immediately after a
    restart, then updates whenever signal_savings_update() fires."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = 0.0
        self._entry = entry

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        if last_state is not None:
            value = read_float_state(last_state)
            if value is not None:
                self._attr_native_value = value

        # Claus, 2026-10-16: don't rely solely on the dispatcher signal
        # for this entity's value right after a restart. PwMngtSavings
        # DataSensor (sibling entity, same config entry) is added to hass
        # before these headline sensors (see sensor.py's async_setup_
        # entry), so its own async_added_to_hass() -- which re-seeds the
        # ledger and sends the one-shot startup dispatch -- has already
        # run and fired *before* async_dispatcher_connect() below even
        # subscribes, every single restart, so that one dispatch is
        # always missed. Read the live value straight off the sibling's
        # own state instead: it's already there by now, since entities
        # added in the same async_add_entities() call have their
        # async_added_to_hass() awaited one at a time, in order. Only
        # overrides the possibly-stale restored value above if the
        # sibling and its attribute are actually there.
        live_value = self._read_live_value()
        if live_value is not None:
            self._attr_native_value = live_value

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_savings_update(self._entry.entry_id),
                self._handle_update,
            )
        )
        self.async_write_ha_state()

    def _read_live_value(self) -> float | None:
        entity_id = _savings_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        own = _read_float_attribute(state, _PRODUCTION)
        battery = _read_float_attribute(state, _BATTERY)
        if own is None or battery is None:
            return None
        values = headline_values(
            own,
            battery,
            _read_float_attribute(state, _EXPORT) or 0.0,
            _read_float_attribute(state, _BATTERY_EXPORT) or 0.0,
        )
        return values.get(self.entity_description.key)

    @callback
    def _handle_update(self, values: dict[str, float]) -> None:
        value = values.get(self.entity_description.key)
        if value is None:
            return
        self._attr_native_value = value
        self.async_write_ha_state()


def _period_start(period: str, period_id: str | None) -> datetime | None:
    """Local start of a period from its id (SAVINGS_PERIODS format) -- the
    period sensors' last_reset."""
    if not period_id:
        return None
    try:
        start = datetime.strptime(period_id, SAVINGS_PERIODS[period])
    except (KeyError, ValueError):
        return None
    return start.replace(tzinfo=dt_util.get_default_time_zone())


class PwMngtSavingsPeriodSensor(LastPeriodMixin, RestoreEntity, SensorEntity):
    """Issue #53: one period total (own production or battery, today /
    this month / this year) -- see PwM_SAVINGS_PERIOD_SENSORS. May go
    down, so state_class "total" with last_reset at the period start
    instead of total_increasing. Same startup handling as
    PwMngtSavingsHeadlineSensor: restored value, then the live one off
    savings_data's attributes, then the dispatcher signal.

    Issue #151: last_period is the value the period ended at --
    savings_data writes the final total (with the hour 23-24, booked at
    00:01) under the old period id before it rolls over."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = 0.0
        self._attr_last_reset = None
        self._entry = entry
        _kind, self._period = ADJUSTABLE_SAVINGS_PERIODS[description.key]
        self._period_id: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        if last_state is not None:
            value = read_float_state(last_state)
            if value is not None:
                self._attr_native_value = value
        # Booked at hh:01 -- read the statistics an hour after each boundary.
        self._async_init_last_period(last_state, self._period, offset_hours=1)

        entity_id = _savings_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is not None:
            value = _read_float_attribute(state, self.entity_description.key)
            ids = state.attributes.get("period_ids")
            if value is not None and isinstance(ids, dict):
                self._apply(value, ids.get(self._period))

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_savings_periods(self._entry.entry_id),
                self._handle_update,
            )
        )
        self.async_write_ha_state()

    def _apply(self, value: float, period_id: str | None) -> None:
        if None not in (self._period_id, period_id) and period_id != self._period_id:
            self._set_last_period(self._attr_native_value)
        self._period_id = period_id
        self._attr_native_value = value
        self._attr_last_reset = _period_start(self._period, period_id)

    @callback
    def _handle_update(self, totals: dict[str, float], ids: dict[str, str | None]) -> None:
        value = totals.get(self.entity_description.key)
        if value is None:
            return
        self._apply(value, ids.get(self._period))
        self.async_write_ha_state()
