"""Select entities for PwMngt: the hub, PwM PV, PwM EV, the chargers and cars.

The EV selects (PwM EV and the chargers) are settings the EV Charging
segment reads (issue #40) -- most of them nothing reacts to yet; the
charger command (data/charger_command.py) reads the others. Each car has its
own selects (issue #206) -- its settings live in its config subentry.

Option lists below were read directly from the "options" attribute of the
matching Node-RED Companion select entities for Ladeboks 1 (via Developer
Tools -> Template, read-only), then translated to English.

Note: "ordered_phases", "state" and "surplus_charging_active" used to live
here but were moved to sensor.py as read-only ENUM sensors. They are values
the automation reports (not something the user picks from a dropdown), so
Select was the wrong entity type for them -- see CHARGER_SENSORS in
sensor.py instead.
"""

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import RestoreEntity

from .base import PwMngtSelectEntityDescription, use_description_key_as_translation_key
from .const import (
    CAR_CHARGE_PERIOD,
    CAR_DAILY_LIMIT,
    CAR_DAILY_LIMITS,
    CAR_DAILY_NONE,
    CAR_GUEST,
    CAR_PERIOD_WEEKDAYS,
    CAR_PERIODS,
    CHARGER_OPTION_TYPE,
    DEFAULT_PRICE_DIFFERENCE,
    DOMAIN,
    PRICE_DIFFERENCE_OPTIONS,
)
from .data.car_data import change_car, get_car_sessions, signal_cars
from .data.charger_command import signal_charger_setting
from .helpers.charger_options_helper import async_store_charger_option, charger_option
from .devices import car_device_info, charger_device_info, ev_device_info, ev_installed, hub_device_info, installed_chargers, pv_device_info
from .properties import pv_properties
from .properties.car_properties import (
    DEFAULT_KM_PER_KWH,
    Car,
    async_set_standard_car,
    async_update_car,
    car_by_id,
    cars,
    standard_car,
)

# Issue #201: picking one of these on a charger runs Charger command at once.
_CHARGER_COMMAND_SETTINGS = frozenset({"defer_surplus_charging", "pv_max_price"})

LOGGER = logging.getLogger(__name__)


def signal_set_battery_command(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py (and battery_sell_
    decision.py, battery_hold.py) sends to set battery_command
    programmatically (Node-RED: "Bestem ladeeffekt" and
    the "SOC >= target" gate both write select.pv_batteri_styring
    directly). Payload: the option to select."""
    return f"{DOMAIN}_{entry_id}_set_battery_command"


def signal_manual_charge(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py sends while a manual
    "Charge now" runs (issue #17): payload is the level to set (the fuse
    check's step down/up, "internal" while paused)."""
    return f"{DOMAIN}_{entry_id}_manual_charge"


def signal_manual_charge_ended(entry_id: str) -> str:
    """Dispatcher signal data/battery_charge_level.py sends when a manual
    charge is done: payload is the command it ends with (battery_hold.
    stop_command(), issue #219)."""
    return f"{DOMAIN}_{entry_id}_manual_charge_ended"


def signal_start_manual_charge(entry_id: str) -> str:
    """Issue #112: dispatcher signal from services.py (pwmngt.charge_now) --
    start a manual charge. Payload: the charge_now_* option and the SoC (%)
    it stops at."""
    return f"{DOMAIN}_{entry_id}_start_manual_charge"


def signal_sell_override(entry_id: str) -> str:
    """Dispatcher signal data/battery_sell_decision.py sends when the
    "force sell" override boolean changes (issue #51). Payload: one of
    SELL_OVERRIDE_START / SELL_OVERRIDE_RESTORE / SELL_OVERRIDE_FORGET."""
    return f"{DOMAIN}_{entry_id}_sell_override"


# Issue #51 payloads for signal_sell_override():
# - START: the override turned on -- remember the current battery_command
#   and switch to "block_charging".
# - RESTORE: the override turned off in manual battery mode -- put the
#   remembered command back, but only while battery_command is still the
#   override's "block_charging" (a command the user picked meanwhile wins).
# - FORGET: the override turned off in auto mode -- the sell decision
#   decides from here, so the remembered command (possibly stale, e.g. a
#   finished night charge) is just dropped.
SELL_OVERRIDE_START = "start"
SELL_OVERRIDE_RESTORE = "restore"
SELL_OVERRIDE_FORGET = "forget"


# battery_command options that charge the battery from the grid. Picked by
# the user (the battery card's "Charge now" buttons), one of these starts
# a manual charge -- see PwMngtSelect.async_select_option().
CHARGE_NOW_OPTIONS = frozenset(
    {"charge_now_25", "charge_now_50", "charge_now_75", "charge_now_100"}
)

# battery_command attribute holding the level of a running manual charge
# (None when there is none). Read by data/battery_charge_level.py and the
# battery card (www/pwm-cards.js).
ATTR_MANUAL_CHARGE = "manual_charge"

# Issue #112: battery_command attribute holding the SoC (%) a running
# manual charge stops at -- 100 unless chosen on the battery card.
ATTR_MANUAL_CHARGE_TARGET = "manual_charge_target"
MANUAL_CHARGE_FULL = 100.0

# battery_command attribute holding the command that was active when the
# "force sell" override turned on (issue #51; None when not overriding).
# An attribute, so it survives a Home Assistant restart while the
# override is on.
ATTR_COMMAND_BEFORE_SELL_OVERRIDE = "command_before_sell_override"

# battery_command attribute with what the fuse check behind the last
# command change from data/battery_charge_level.py read and decided (issue
# #101). Only taken along with a change of the command itself, so it never
# causes an attribute-only state change (Node-RED's translator listens).
ATTR_LAST_FUSE_CHECK = "last_fuse_check"

_COMMAND_INTERNAL = "internal"
_COMMAND_BLOCK_CHARGING = "block_charging"

# Issue #192: shown once, under the "PwM EV" device's "Configuration" tab
# -- shared by every charger. The unique_ids are still the hub's
# ("<entry>_<key>") so a setting survives the move from the hub.
# Node-RED's "Ladebokse PV styring" (battery reserve while charging on
# solar) is deliberately gone: PwMngt only does Node-RED's "Auto" (#40).
PwM_EV_CONFIG_SELECTS: list[PwMngtSelectEntityDescription] = [
    # Old key="ladeboks_1_opsaetning"
    # Old name="Ladeboks 1 opsætning"
    PwMngtSelectEntityDescription(
        key="charger1_type",
        name="Charger1 type",
        icon="mdi:ev-station",
        entity_category=EntityCategory.CONFIG,
        options=["Not installed", "Wallbox", "Easee", "Other"],
        # Issue #82: a new installation has no charger until one is picked
        # (Node-RED's own default was Claus's Wallbox).
        default_option="Not installed",
    ),
    # Old key="ladeboks_2_opsaetning"
    # Old name="Ladeboks 2 opsætning"
    PwMngtSelectEntityDescription(
        key="charger2_type",
        name="Charger2 type",
        icon="mdi:ev-station",
        entity_category=EntityCategory.CONFIG,
        options=["Not installed", "Wallbox", "Easee", "Other"],
        # Issue #82: a new installation has no charger until one is picked
        # (Node-RED's own default was Claus's Wallbox).
        default_option="Not installed",
    ),
    # Old key="ladebokse_prioritet"
    # Old name="Ladebokse prioritet"
    PwMngtSelectEntityDescription(
        key="charger_priority",
        name="Charger priority",
        icon="mdi:sort-numeric-ascending",
        entity_category=EntityCategory.CONFIG,
        options=["Charger1", "Charger2"],
        default_option="Charger1",
    ),
    # Old key="ladebokse_min_andel_af_solcelle_strom"
    # Old name="Ladebokse min. andel af solcelle strøm (%)"
    PwMngtSelectEntityDescription(
        key="minimum_solar_power_to_charge",
        name="Minimum solar power to charge (%)",
        icon="mdi:solar-power",
        entity_category=EntityCategory.CONFIG,
        options=["90", "80", "70", "60", "50", "40", "30", "20", "10"],
        default_option="90",
    ),
    # Old key="ladebokse_max_afladning_fra_solcelle_batteri"
    # Old name="Ladebokse max afladning fra solcelle batteri"
    # A running solar charge may go on taking from the house battery down
    # to this SoC (never below battery_data's min SoC, issue #193).
    PwMngtSelectEntityDescription(
        key="buffer_minimum_soc",
        name="Buffer minimum SoC",
        icon="mdi:battery-arrow-down",
        entity_category=EntityCategory.CONFIG,
        options=["Not installed", "95", "90", "85", "80", "75", "70", "65", "60"],
        # Issue #192: Node-RED's own setting at Claus's.
        default_option="90",
    ),
    # Old key="ladebokse_minimum_pa_solcelle_batteri"
    # Old name="Ladebokse minimum på solcelle batteri"
    # A solar charge only starts with the house battery at this SoC or more.
    PwMngtSelectEntityDescription(
        key="buffer_maximum_soc",
        name="Buffer maximum SoC",
        icon="mdi:battery-arrow-up",
        entity_category=EntityCategory.CONFIG,
        options=["Not installed", "95", "90", "85", "80", "75", "70", "65", "60"],
        default_option="95",
    ),
    # Old key="ladebokse_max_belastning"
    # Old name="Ladebokse max belastning"
    PwMngtSelectEntityDescription(
        key="chargers_max_load_combined",
        name="Chargers max load (Combined)",
        icon="mdi:fuse",
        entity_category=EntityCategory.CONFIG,
        options=["16", "20", "25", "30", "32"],
        default_option="16",
    ),
]

# Shown once, under the main "PwM" hub device's "Configuration" tab --
# not tied to a specific charger.
PwM_CONFIG_SELECTS: list[PwMngtSelectEntityDescription] = [
    # Read from the "Strøm" card on the Konfiguration dashboard, then
    # translated to English. All five live source entities below are
    # input_select helpers (not Node-RED-provided).
    # Old key="stromafregning_periode" (input_select.stromafregning_periode)
    # Old name="Strømafregning periode"
    PwMngtSelectEntityDescription(
        key="billing_period",
        name="Billing period",
        icon="mdi:calendar-month",
        entity_category=EntityCategory.CONFIG,
        options=["Month", "Quarter"],
        default_option="Month",
    ),
    # Old key="afgift_pa_el" (input_select.afgift_pa_el)
    # Old name="El afgift"
    PwMngtSelectEntityDescription(
        key="electricity_tax",
        name="Electricity tax",
        icon="mdi:receipt-text",
        entity_category=EntityCategory.CONFIG,
        options=["Full", "Reduced (electric heating)"],
        default_option="Full",
    ),
    # Old key="stromafregning" (input_select.stromafregning)
    # Old name="Strømafregning"
    # Fixed-price vs. variable (spot) billing. Read by
    # data/battery_charge_decision.py (Skal batteri lades) -- on a fixed
    # price there's no price spread to exploit, so it never recommends a
    # grid charge.
    PwMngtSelectEntityDescription(
        key="billing_method",
        name="Billing method",
        icon="mdi:cash-sync",
        entity_category=EntityCategory.CONFIG,
        options=["Variable", "Fixed price"],
        default_option="Variable",
    ),
    # Old key="tarif_sikring" (input_select.tarif_sikring)
    # Old name="Tarifsikring størrelse (Ampere)"
    PwMngtSelectEntityDescription(
        key="tariff_fuse_size",
        name="Tariff fuse size (Ampere)",
        icon="mdi:fuse",
        entity_category=EntityCategory.CONFIG,
        options=["25", "35", "50", "63"],
        default_option="25",
    ),
]

# Shown once, under the "PwM PV" Solar PV Plant device's "Configuration"
# tab -- a device related to the hub, for the Solar PV Plant specifically.
# Read from the "Solcelle anlaeg" card on the Konfiguration dashboard, then
# translated to English. Three of the four live source entities are
# input_select helpers (not Node-RED-provided), the fourth is a real select.
PwM_PV_CONFIG_SELECTS: list[PwMngtSelectEntityDescription] = [
    # Old key="battery_size" (input_select.battery_size)
    # Old name="Batteri antal kWh"
    PwMngtSelectEntityDescription(
        key="battery_size",
        name="Battery size (kWh)",
        icon="mdi:home-battery",
        entity_category=EntityCategory.CONFIG,
        options=["None"] + [str(size) for size in range(1, 97)],
        default_option="8",
    ),
    # New -- no Node-RED counterpart: Node-RED assumes the battery is
    # discharged to 5 %. Claus's Growatt batteries stop at 10 %, so the
    # level is configurable (Claus, 27-10-2026). Only used in PwMngt's own
    # calculations (battery nightly target, min_soc, battery ledger); it
    # never changes the inverter's own discharge limit -- hence the name.
    # Read through pv_properties.battery_min_soc().
    PwMngtSelectEntityDescription(
        key="battery_min_soc",
        name="Battery minimum SoC, calculation only (%)",
        icon="mdi:battery-10",
        entity_category=EntityCategory.CONFIG,
        options=[str(percent) for percent in range(0, 31)],
        default_option="5",
    ),
    # Old key="history_period_days" (input_select.historik_periode)
    # Old name="Antal dage til historik"
    PwMngtSelectEntityDescription(
        key="history_period_days",
        name="History period (days)",
        icon="mdi:history",
        entity_category=EntityCategory.CONFIG,
        options=["7", "14", "21", "30"],
        default_option="7",
    ),
    # Old key="solar_inverter_max_ac_kw" (input_select.sol_inverter_max)
    # Old name="Sol inverter max ydeevne AC KW"
    # data/battery_hold.py takes 1 % of it as one Growatt-% (issue #54).
    PwMngtSelectEntityDescription(
        key="solar_inverter_max_ac_kw",
        name="Solar inverter max AC output (kW)",
        icon="mdi:solar-power",
        entity_category=EntityCategory.CONFIG,
        options=["0", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"],
        default_option="5",
    ),
    # Old key="PV_battery_max_charge_effect" (select.pv_battery_max_charge_effect)
    # Old name="PV batteri max ladeeffekt"
    # The battery's max charge power (W). Read by data/battery_charge_decision.py
    # (Skal batteri lades) and data/battery_charge_level.py (Bestem ladeeffekt)
    # -- a fixed config value, not a mirror of anything the inverter itself
    # reports, so it lives here rather than in the entity_map.
    PwMngtSelectEntityDescription(
        key="battery_max_charge_effect",
        name="Battery max charge effect (W)",
        icon="mdi:lightning-bolt",
        entity_category=EntityCategory.CONFIG,
        # Issue #38 (Claus, 2026-11-05): 1000-15000 W in steps of 500 -- the
        # three fixed values (2800/6000/15000) didn't fit e.g. Kasper's
        # Kostal (~4500 W). Still a select, so the entity_id Claus's
        # Node-RED translator reads stays the same.
        options=[str(watts) for watts in range(1000, 15001, 500)],
        default_option="6000",
    ),
    # Old key="pv_battery_mode" (select.pv_battery_mode), from Node-RED.
    # Old name="PV battery mode"
    # Declared in Node-RED but never actually read by any of its function
    # nodes -- wired up for real here (Claus, 2026-10-14): while this is
    # "manual", the whole charge/no-charge automation (data/battery_
    # charge_decision.py and data/battery_charge_level.py) doesn't run at
    # all; battery_command is then only ever whatever is set by hand.
    PwMngtSelectEntityDescription(
        key="battery_mode",
        name="Battery mode",
        icon="mdi:toggle-switch-outline",
        entity_category=EntityCategory.CONFIG,
        options=["auto", "manual"],
        default_option="auto",
    ),
    # Old key="pv_batteri_pris_difference"
    # Old name="pv batteri pris difference"
    # DIFF (issue #50): how much (kr/kWh) an evening hour must cost above
    # the charge price -- in Node-RED the average price difference to the
    # 5 most expensive evening hours. See
    # data/battery_charge_decision.py.
    PwMngtSelectEntityDescription(
        key="pv_battery_price_difference",
        name="PV battery price difference",
        icon="mdi:currency-usd",
        entity_category=EntityCategory.CONFIG,
        options=PRICE_DIFFERENCE_OPTIONS,
        default_option=DEFAULT_PRICE_DIFFERENCE,
    ),
    # New (issue #64, Claus 2026-11-09) -- no Node-RED counterpart: how much
    # (kr/kWh) an hour's sale price (spot without VAT) must lie above
    # tonight's charge price (incl. everything and the charge loss) before
    # the night charge also charges for selling in it. "0.00" = off. See
    # data/battery_charge_decision.py.
    PwMngtSelectEntityDescription(
        key="pv_battery_sell_price_difference",
        name="PV battery sell price difference",
        icon="mdi:cash-plus",
        entity_category=EntityCategory.CONFIG,
        options=["0.00", "0.25", "0.50", "0.75", "1.00", "1.25", "1.50", "1.75",
                 "2.00", "2.50", "3.00"],
        default_option="0.00",
    ),
    # New (issue #141, Claus 2026-11-28) -- no Node-RED counterpart: the
    # night charge goes to 100 % less the room tomorrow's expected PV
    # surplus fills whenever its charge hours cost at most this on average (kr/kWh, the purchase price incl.
    # everything), also when no hour tomorrow pays for it. "0.00" = off.
    # See data/battery_charge_decision.py.
    PwMngtSelectEntityDescription(
        key="pv_battery_always_charge_price",
        name="Always charge battery below price",
        icon="mdi:battery-charging-100",
        entity_category=EntityCategory.CONFIG,
        options=[f"{tenths / 10:.2f}" for tenths in range(0, 26)],
        default_option="0.00",
    ),
    # New -- no "Old key"/"Old name", this field didn't exist before the
    # Options wizard's own "Inverter" page (config_flow.py's
    # async_step_pv_inverter). Same convenience-mirror pattern as
    # charger1_type/charger2_type above: this entity is the actual source
    # of truth the wizard writes through to and reads back from, so it's
    # what drives auto-filling the Solar PV Plant page's Core group (see
    # INVERTER_CORE_AUTO_DETECT_NAMES in const.py) -- picking a brand here
    # doesn't do anything else on its own yet.
    PwMngtSelectEntityDescription(
        key="inverter_type",
        name="Inverter type",
        icon="mdi:solar-power-variant",
        entity_category=EntityCategory.CONFIG,
        options=["Not installed", "Kostal Plenticore", "Growatt"],
        default_option="Not installed",
    ),
    # Old key="PV_batteri_target_sluttid" (select.pv_batteri_target_sluttid), from Node-RED.
    # Old name="Slut tid for target"
    # When the battery should have reached battery_nightly_target. Read by
    # data/battery_data.py. Plain clock times -- nothing to translate.
    PwMngtSelectEntityDescription(
        key="battery_target_end_time",
        name="Battery target end time",
        icon="mdi:battery-clock",
        entity_category=EntityCategory.CONFIG,
        options=["13:30", "16:45"],
        default_option="16:45",
    ),
    # Old key="PV_batteri_styring" (select.pv_batteri_styring), from Node-RED.
    # Old name="PV_batteri_kommando"
    # The command currently given to the battery. In Node-RED many flows
    # write it (and the user can set it by hand). In PwMngt, written by
    # data/battery_charge_level.py ("charge_now_*"/"internal", tonight's
    # grid charge) and data/battery_sell_decision.py ("block_charging"/
    # "internal", daytime selling) and data/battery_hold.py ("hold_min_
    # soc"/"internal", Growatt only) -- and read by data/battery_data.py
    # (its "block_charging" restart-plan check). Options are translation
    # keys; the display text (English/Danish) lives in strings.json /
    # translations/*.json under entity.select.battery_command.state.
    # Node-RED's "Bloker batteri" isn't offered -- nothing sets it any
    # more (Claus, 2026-11-04, issue #29); a restored "block_battery"
    # isn't an option, so the select starts on "internal".
    PwMngtSelectEntityDescription(
        key="battery_command",
        name="Battery command",
        icon="mdi:home-battery-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        options=[
            "internal",          # Old: "Intern"
            "block_charging",    # Old: "Bloker ladning"
            "charge_now_25",     # Old: "Lad nu - 25% effekt"
            "charge_now_50",     # Old: "Lad nu - 50% effekt"
            "charge_now_75",     # Old: "Lad nu - 75% effekt"
            "charge_now_100",    # Old: "Lad nu - 100% effekt"
            "discharge_now_25",  # Old: "Aflad nu - 25% effekt"
            "discharge_now_50",  # Old: "Aflad nu - 50% effekt"
            "discharge_now_75",  # Old: "Aflad nu - 75% effekt"
            "discharge_now_100", # Old: "Aflad nu - 100% effekt"
            "hold_min_soc",      # New: data/battery_hold.py (Growatt).
        ],
        default_option="internal",
    ),
]

# Shown under each charger device's "Configuration" tab (set once, rarely changed).
PwM_CHARGER_CONFIG_SELECTS: list[PwMngtSelectEntityDescription] = [
    # Issue #206: "ladeboks_X_effektivitet" (km per kWh), "ladeboks_X_daglig_
    # opladning" and "ladeboks_X_periode" belong to the car -- see
    # CAR_SELECTS below and car_flow.py. "ladeboks_X_minimum_raekkeevne"
    # (minimum range) isn't ported (Claus 2026-12-18: not now).
    # Old key="ladeboks_1_udskyd_pv" (ladeboks_2_... equivalent for Charger2)
    # Old name="ladeboks_1_udskyd_pv" (Ladeboks 2 ... equivalent for Charger2)
    PwMngtSelectEntityDescription(
        key="defer_surplus_charging",
        name="Defer surplus charging",
        icon="mdi:solar-power",
        entity_category=EntityCategory.CONFIG,
        options=["Inactive", "4 hours", "Until tomorrow"],
        default_option="Inactive",
    ),
    # Old key="ladeboks_1_max_ampere_manuel_ladning" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 max ampere manuel ladning" (Ladeboks 2 ... equivalent for Charger2)
    PwMngtSelectEntityDescription(
        key="charger_max_load",
        name="Charger max load",
        icon="mdi:current-ac",
        entity_category=EntityCategory.CONFIG,
        options=["6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16"],
        default_option="16",
    ),
    # Old key="ladeboks_1_pv_max_pris" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 pv max pris" (Ladeboks 2 ... equivalent for Charger2)
    # No solar charge while the hour's sale price (kr/kWh, what the power
    # would earn if sold -- hub_properties.sale_price_now()) is above this;
    # a running one stops. Node-RED used the spot price incl. VAT (#193).
    PwMngtSelectEntityDescription(
        key="pv_max_price",
        name="Solar charging max sale price",
        icon="mdi:cash-lock",
        entity_category=EntityCategory.CONFIG,
        options=["Charge always", "0.10", "0.20", "0.30", "0.40", "0.50", "0.60", "0.70", "0.80",
                 "0.90", "1.00"],
        default_option="Charge always",
    ),
    # Old key="ladeboks_1_faseskift" is not a setting (issue #194, Claus
    # 2026-12-15): an Easee may switch phases, a Wallbox may not --
    # data/charger_command.py's can_switch_phases().
]

# Issue #206: shown on each car's device -- day-to-day choices; the rest of
# the car is changed in its dialog (car_flow.py).
CAR_SELECTS: list[PwMngtSelectEntityDescription] = [
    # Old key="ladeboks_1_daglig_opladning" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 daglig opladning" (Ladeboks 2 ... equivalent for Charger2)
    PwMngtSelectEntityDescription(
        key=CAR_DAILY_LIMIT,
        name="Daily charge limit",
        icon="mdi:battery-clock",
        entity_category=EntityCategory.CONFIG,
        options=CAR_DAILY_LIMITS,
        default_option=CAR_DAILY_NONE,
    ),
    # Old key="ladeboks_1_periode" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 periode" (Ladeboks 2 ... equivalent for Charger2)
    PwMngtSelectEntityDescription(
        key=CAR_CHARGE_PERIOD,
        name="Charge period",
        icon="mdi:calendar-clock",
        entity_category=EntityCategory.CONFIG,
        options=CAR_PERIODS,
        default_option=CAR_PERIOD_WEEKDAYS,
    ),
]

# Issue #206, on each charger -- no Node-RED counterpart.
CURRENT_CAR_DESCRIPTION = PwMngtSelectEntityDescription(key="car", name="Car", icon="mdi:car-electric")
STANDARD_CAR_DESCRIPTION = PwMngtSelectEntityDescription(
    key="standard_car",
    name="Standard car",
    icon="mdi:car-cog",
    entity_category=EntityCategory.CONFIG,
)

# Issue #192: Node-RED's day-to-day charger selects -- "efterfyld"
# (top-up), "opstart" (startup) and "kommando" (command) -- are not ported
# as settings: the charger command (#193) reports what PwMngt decides, and
# #194 brings "skip the daily charge tonight".


def _nearest_numeric_option(value: str, options: list[str]) -> str | None:
    """The option closest to value when both are numbers, else None."""
    try:
        target = float(value)
        numeric = [(abs(float(option) - target), option) for option in options]
    except (TypeError, ValueError):
        return None
    return min(numeric)[1] if numeric else None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up select entities for the hub, PwM PV, PwM EV and each charger."""
    entities = []

    for description in PwM_CONFIG_SELECTS:
        entities.append(PwMngtSelect(description, entry))

    for description in PwM_PV_CONFIG_SELECTS:
        entities.append(PwMngtSelect(description, entry, pv=True))

    if ev_installed(entry):
        for description in PwM_EV_CONFIG_SELECTS:
            entities.append(PwMngtSelect(description, entry, ev=True))

    for charger in installed_chargers(entry):
        for description in PwM_CHARGER_CONFIG_SELECTS:
            entities.append(PwMngtSelect(description, entry, charger))
        entities.append(PwMngtCurrentCarSelect(CURRENT_CAR_DESCRIPTION, entry, charger))
        entities.append(PwMngtStandardCarSelect(STANDARD_CAR_DESCRIPTION, entry, charger))

    use_description_key_as_translation_key(entities)
    async_add_entities(entities)

    if ev_installed(entry):
        for car in cars(entry):
            car_entities = [PwMngtCarSettingSelect(description, entry, car) for description in CAR_SELECTS]
            use_description_key_as_translation_key(car_entities)
            # With the car's subentry, so deleting the car takes them along.
            async_add_entities(car_entities, config_subentry_id=car.car_id)


class PwMngtSelect(SelectEntity, RestoreEntity):
    """A scaffolded PwMngt select entity. No live behaviour yet.

    Restores its last chosen option on startup -- without this, every
    config entry reload (e.g. the automatic one ~2s after finishing the
    options wizard, see PwMngtOptionsFlow._do_update) would silently
    recreate the entity with description.default_option, discarding
    whatever the user had picked (this bit charger1_type/charger2_type in
    practice: picking a type on the EV Charging wizard page, then
    finishing the wizard, reset it right back to the default).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: PwMngtSelectEntityDescription,
        entry: ConfigEntry,
        charger: dict | None = None,
        pv: bool = False,
        ev: bool = False,
    ) -> None:
        self.entity_description = description
        if ev:
            # Issue #192: on PwM EV, but with the hub's unique_id it had
            # before -- the user's setting moves along with it.
            self._attr_unique_id = f"{entry.entry_id}_{description.key}"
            self._attr_device_info = ev_device_info(entry)
        elif pv:
            # PV-device-level entity: belongs to the related "PwM PV" device.
            self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
            self._attr_device_info = pv_device_info(entry)
        elif charger is None:
            # Hub-level entity: belongs to the general "PwM" device.
            self._attr_unique_id = f"{entry.entry_id}_{description.key}"
            self._attr_device_info = hub_device_info(entry)
        else:
            self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
            self._attr_device_info = charger_device_info(entry, charger)
        self._attr_current_option = description.default_option
        self._entry_id = entry.entry_id
        self._entry = entry
        # Issue #203: "<charger id>_type" on PwM EV shows the wizard's pick
        # from the options (helpers/charger_options_helper.py).
        self._type_of_charger = (
            description.key.removesuffix("_type")
            if ev and description.key.endswith("_type")
            else None
        )
        self._is_battery_command = description.key == "battery_command"
        # Issue #17: level of a running manual charge (battery_command only).
        self._manual_charge: str | None = None
        # Issue #112: the SoC (%) it stops at.
        self._manual_charge_target: float | None = None
        # Issue #51: battery_command before the "force sell" override.
        self._command_before_sell_override: str | None = None
        # Issue #101: the last fuse check (battery_command only).
        self._last_fuse_check: dict | None = None

    @property
    def extra_state_attributes(self) -> dict | None:
        if not self._is_battery_command:
            return None
        return {
            ATTR_MANUAL_CHARGE: self._manual_charge,
            ATTR_MANUAL_CHARGE_TARGET: self._manual_charge_target,
            ATTR_COMMAND_BEFORE_SELL_OVERRIDE: self._command_before_sell_override,
            ATTR_LAST_FUSE_CHECK: self._last_fuse_check,
        }

    async def async_added_to_hass(self) -> None:
        """Restore the last chosen option -- see the class docstring for
        why this matters here specifically."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in self.entity_description.options:
            self._attr_current_option = last_state.state
        elif last_state is not None:
            nearest = _nearest_numeric_option(last_state.state, self.entity_description.options)
            if nearest is not None:
                # A numeric option list that changed (issue #38: 2800 W is
                # no longer an option) -- the closest one keeps the user's
                # setting rather than falling back to the default.
                LOGGER.info(
                    "%s: '%s' is no longer an option -- using '%s'",
                    self.entity_id,
                    last_state.state,
                    nearest,
                )
                self._attr_current_option = nearest
        if self._type_of_charger is not None:
            stored = charger_option(self._entry, self._type_of_charger, CHARGER_OPTION_TYPE)
            if stored in self.entity_description.options:
                self._attr_current_option = stored

        if self._is_battery_command:
            if last_state is not None:
                manual_charge = last_state.attributes.get(ATTR_MANUAL_CHARGE)
                if manual_charge in CHARGE_NOW_OPTIONS:
                    self._manual_charge = manual_charge
                    target = last_state.attributes.get(ATTR_MANUAL_CHARGE_TARGET)
                    self._manual_charge_target = (
                        float(target) if isinstance(target, (int, float)) else MANUAL_CHARGE_FULL
                    )
                before_override = last_state.attributes.get(ATTR_COMMAND_BEFORE_SELL_OVERRIDE)
                if before_override in self.entity_description.options:
                    self._command_before_sell_override = before_override
            # data/battery_charge_level.py ("Bestem ladeeffekt" and the
            # "SOC >= target" gate) sets this one programmatically.
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal_set_battery_command(self._entry_id),
                    self._handle_set_option,
                )
            )
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal_manual_charge(self._entry_id),
                    self._handle_manual_charge,
                )
            )
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal_manual_charge_ended(self._entry_id),
                    self._handle_manual_charge_ended,
                )
            )
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal_start_manual_charge(self._entry_id),
                    self._handle_start_manual_charge,
                )
            )
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal_sell_override(self._entry_id),
                    self._handle_sell_override,
                )
            )

    @callback
    def _handle_set_option(self, option: str, fuse_check: dict | None = None) -> None:
        if option not in self.entity_description.options:
            LOGGER.warning("%s: ignoring unknown option '%s'", self.entity_id, option)
            return
        if self._manual_charge is not None:
            # Issue #17 (Claus, 2026-11-03): a manual charge has priority
            # over the automation (night charge, sell decision, battery
            # hold, postpone) -- it only ends when stopped by hand or full.
            LOGGER.debug(
                "%s: manual charge running -- ignoring '%s' from the automation",
                self.entity_id,
                option,
            )
            return
        self._set_command(option, fuse_check)

    @callback
    def _handle_manual_charge(self, option: str, fuse_check: dict | None = None) -> None:
        if self._manual_charge is None:
            return
        if option not in self.entity_description.options:
            LOGGER.warning("%s: ignoring unknown option '%s'", self.entity_id, option)
            return
        self._set_command(option, fuse_check)

    @callback
    def _handle_manual_charge_ended(self, option: str) -> None:
        if self._manual_charge is None:
            return
        self._manual_charge = None
        self._manual_charge_target = None
        self._set_command(option, None)

    def _set_command(self, option: str, fuse_check: dict | None) -> None:
        if option != self._attr_current_option:
            # ATTR_LAST_FUSE_CHECK: only with a change of the command.
            # Any other change clears it -- the check didn't cause it.
            self._last_fuse_check = fuse_check
        self._attr_current_option = option
        self.async_write_ha_state()

    @callback
    def _handle_sell_override(self, action: str) -> None:
        """Issue #51 -- see SELL_OVERRIDE_* for the three actions."""
        if self._manual_charge is not None:
            # Issue #17: a manual charge outranks the override as well.
            LOGGER.debug("%s: manual charge running -- ignoring sell override", self.entity_id)
            return
        previous = self._attr_current_option
        if action == SELL_OVERRIDE_START:
            # Turning on twice keeps the first remembered command.
            if self._command_before_sell_override is None:
                self._command_before_sell_override = self._attr_current_option
            self._attr_current_option = _COMMAND_BLOCK_CHARGING
        elif action == SELL_OVERRIDE_RESTORE:
            if self._attr_current_option == _COMMAND_BLOCK_CHARGING:
                self._attr_current_option = (
                    self._command_before_sell_override or _COMMAND_INTERNAL
                )
            self._command_before_sell_override = None
        elif action == SELL_OVERRIDE_FORGET:
            self._command_before_sell_override = None
        else:
            LOGGER.warning("%s: ignoring unknown sell override action '%s'", self.entity_id, action)
            return
        if self._attr_current_option != previous:
            self._last_fuse_check = None
        self.async_write_ha_state()

    @callback
    def _handle_start_manual_charge(self, option: str, target: float) -> None:
        """Issue #112: a manual charge at this level that stops at target
        (SoC %) -- otherwise the same as picking the level by hand."""
        if option not in CHARGE_NOW_OPTIONS:
            LOGGER.warning("%s: ignoring unknown charge level '%s'", self.entity_id, option)
            return
        LOGGER.info("%s set to '%s' until %s %% SoC", self.entity_id, option, target)
        self._manual_charge = option
        self._manual_charge_target = float(target)
        self._command_before_sell_override = None
        if option != self._attr_current_option:
            self._last_fuse_check = None
        self._attr_current_option = option
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        """Store the chosen option locally. On battery_command, a
        charge_now_* picked by the user starts a manual charge and any
        other option ends it (issue #17)."""
        LOGGER.info("%s set to '%s'", self.entity_id, option)
        if self._is_battery_command:
            self._manual_charge = option if option in CHARGE_NOW_OPTIONS else None
            # Issue #112: picked directly (not through pwmngt.charge_now),
            # a manual charge runs to full as before.
            self._manual_charge_target = MANUAL_CHARGE_FULL if self._manual_charge else None
            # Issue #51: a command picked by hand takes over from the
            # override -- nothing to restore when it turns off.
            self._command_before_sell_override = None
            if option != self._attr_current_option:
                self._last_fuse_check = None
        self._attr_current_option = option
        self.async_write_ha_state()
        if self._type_of_charger is not None:
            async_store_charger_option(self.hass, self._entry, self._type_of_charger, CHARGER_OPTION_TYPE, option)
        if self.entity_description.key in _CHARGER_COMMAND_SETTINGS:
            async_dispatcher_send(self.hass, signal_charger_setting(self._entry_id))


class _PwMngtChargerCarSelect(SelectEntity):
    """Issue #206: a select on a charger whose options are the cars
    created, by name, and "guest" for a car that isn't ours."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: PwMngtSelectEntityDescription, entry: ConfigEntry, charger: dict) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
        self._attr_device_info = charger_device_info(entry, charger)
        self._entry = entry
        self._charger_id = charger["id"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_cars(self._entry.entry_id), self.async_write_ha_state)
        )

    def _car(self) -> Car | None:
        raise NotImplementedError

    @property
    def options(self) -> list[str]:
        return [CAR_GUEST, *(car.name for car in cars(self._entry))]

    @property
    def current_option(self) -> str:
        car = self._car()
        return car.name if car is not None else CAR_GUEST

    def _car_id_of(self, option: str) -> str | None:
        return next((car.car_id for car in cars(self._entry) if car.name == option), None)

    @callback
    def _changed(self) -> None:
        """Both of the charger's car selects and the cars' sensors show the
        change at once, and Charger command runs."""
        async_dispatcher_send(self.hass, signal_cars(self._entry.entry_id))
        async_dispatcher_send(self.hass, signal_charger_setting(self._entry.entry_id))


class PwMngtStandardCarSelect(_PwMngtChargerCarSelect):
    """The car PwMngt takes to be the one plugged in to this charger."""

    def _car(self) -> Car | None:
        return standard_car(self._entry, self._charger_id)

    async def async_select_option(self, option: str) -> None:
        LOGGER.info("%s set to '%s'", self.entity_id, option)
        async_set_standard_car(self.hass, self._entry, self._charger_id, self._car_id_of(option))
        self._changed()


class PwMngtCurrentCarSelect(_PwMngtChargerCarSelect):
    """The car at this charger now. Picked by hand, it holds until the car
    is unplugged; the session is kept by Charger command over a restart.
    The attributes are what pwm-ev-card shows about the car."""

    def _car(self) -> Car | None:
        return get_car_sessions(self._entry.entry_id).current_car(self._entry, self._charger_id)

    @property
    def extra_state_attributes(self) -> dict:
        car = self._car()
        standard = standard_car(self._entry, self._charger_id)
        attributes = {
            "car_id": car.car_id if car else None,
            "standard_car": standard.name if standard else None,
            "cars": len(cars(self._entry)),
            "km_per_kwh": car.km_per_kwh if car else DEFAULT_KM_PER_KWH,
            # Issue #211: from the car's own efficiency sensor.
            "km_per_kwh_from_car": bool(car and car.efficiency_entity),
            "daily_charge_limit": car.daily_limit if car else None,
            "intelligent": car.intelligent if car else False,
            # Issue #198, for ordering "Full": the unit last used.
            "state_unit": car.state_unit if car else None,
            # The end of the card's slider for what is on the car.
            "full_range_km": round(car.battery_kwh * max(car.km_per_kwh, car.range_km_per_kwh or 0))
            if car and car.battery_kwh
            else None,
            # The cars plugged in to the other chargers, and whether they
            # charge -- the card warns before taking one (Claus 2026-12-20).
            "elsewhere": get_car_sessions(self._entry.entry_id).elsewhere(self._entry, self._charger_id),
        }
        state = get_car_sessions(self._entry.entry_id).states.get(self._charger_id)
        if car is not None and state is not None and (car.intelligent or state.updated_at is not None):
            attributes |= {
                "battery": None if state.soc is None else round(state.soc),
                "range_km": None if state.range_km is None else round(state.range_km),
                "data_updated": state.updated_at.isoformat() if state.updated_at else None,
                "data_known": state.known,
                "data_estimated": state.estimated,
                # Stated on the card, not the car's own (#198).
                "data_stated": not car.intelligent,
                # ... as 0, so most likely not filled in: taken to be empty.
                "data_assumed_empty": state.assumed_empty,
                # ... and from before it was unplugged (#217).
                "data_carried": get_car_sessions(self._entry.entry_id)
                .session(self._charger_id)
                .stated_carried,
            }
        return attributes

    async def async_select_option(self, option: str) -> None:
        LOGGER.info("%s set to '%s'", self.entity_id, option)
        car_id = self._car_id_of(option)
        sessions = get_car_sessions(self._entry.entry_id)
        before = self._car()
        standard = standard_car(self._entry, self._charger_id)
        pick = CAR_GUEST if car_id is None else car_id
        if pick == (standard.car_id if standard is not None else CAR_GUEST):
            # Back on the standard car: it follows that setting again.
            pick = None
        session = sessions.session(self._charger_id)
        if pick != session.pick:
            change_car(session, pick)
        # A car is at one charger at a time: the other charger changes to
        # the car this one had (Claus 2026-12-20).
        for charger_id, car in sessions.resolve_shared_cars(
            self._entry, keep=self._charger_id, preferred=before.car_id if before else None
        ):
            LOGGER.info("%s: car changed to '%s', the car is at %s now", charger_id, car.name if car else CAR_GUEST, self._charger_id)
        self._changed()


class PwMngtCarSettingSelect(SelectEntity):
    """Issue #206: one of a car's day-to-day settings, kept in the car's
    config subentry like the rest of the car."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: PwMngtSelectEntityDescription, entry: ConfigEntry, car: Car) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{car.car_id}_{description.key}"
        self._attr_device_info = car_device_info(entry, car.car_id, car.name)
        self._attr_options = description.options
        self._entry = entry
        self._car_id = car.car_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_cars(self._entry.entry_id), self.async_write_ha_state)
        )

    @property
    def current_option(self) -> str | None:
        car = car_by_id(self._entry, self._car_id)
        if car is None:
            return None
        return car.daily_limit if self.entity_description.key == CAR_DAILY_LIMIT else car.charge_period

    async def async_select_option(self, option: str) -> None:
        LOGGER.info("%s set to '%s'", self.entity_id, option)
        async_update_car(self.hass, self._entry, self._car_id, {self.entity_description.key: option})
        async_dispatcher_send(self.hass, signal_cars(self._entry.entry_id))
        async_dispatcher_send(self.hass, signal_charger_setting(self._entry.entry_id))
