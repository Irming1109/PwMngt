import logging
import voluptuous as vol

from typing import Any

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from homeassistant.data_entry_flow import SectionConfig, section
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.translation import async_get_translations

from .car_flow import PwMngtCarSubentryFlow
from .data.inverter_derived_data import derivable_entity_map_keys
from .devices import CHARGERS
from .helpers.charger_options_helper import charger_option
from .helpers.entity_registry_helper import entity_platform, find_entity_by_name
from .helpers.phone_helper import async_phone_list, picked_phones
from .select import PwM_EV_CONFIG_SELECTS, PwM_PV_CONFIG_SELECTS
from .const import (
    DOMAIN,
    CONF_DEFAULT_NAME,
    CONF_SEGMENTS,
    CONF_CHARGERS,
    CONF_NOTIFY_TARGETS,
    CHARGER_OPTION_CONSUMPTION_SOURCE,
    CHARGER_OPTION_DEVICE,
    CHARGER_OPTION_KEYS,
    CHARGER_OPTION_TYPE,
    CONF_ENTITY_MAP,
    SUBENTRY_TYPE_CAR,
    CONF_ELECTRICITY_PRICE_SURCHARGE,
    ENTITY_KEY_BATTERY_SOC,
    ENTITY_KEY_BATTERY_PV_CHARGED,
    ENTITY_KEY_BATTERY_PV_DISCHARGED,
    ENTITY_KEY_BATTERY_POWER,
    ENTITY_KEY_BATTERY_GRID_CHARGED_DAY,
    ENTITY_KEY_PV1_POWER,
    ENTITY_KEY_PV2_POWER,
    ENTITY_KEY_PV3_POWER,
    ENTITY_KEY_PV_DIRECT_CONSUMPTION,
    ENTITY_KEY_PV_TOTAL_CONSUMPTION,
    ENTITY_KEY_GRID_POWER,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_PV_FORECAST_TODAY,
    ENTITY_KEY_PV_FORECAST_TOMORROW,
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
    ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL,
    ENTITY_KEY_MAIN_FUSE_LOAD_L1,
    ENTITY_KEY_MAIN_FUSE_LOAD_L2,
    ENTITY_KEY_MAIN_FUSE_LOAD_L3,
    ENTITY_KEY_SELL_FORCE_OVERRIDE,
    ENTITY_KEY_KOSTAL_MIN_SOC,
    ENTITY_KEY_KOSTAL_USAGE_MODE,
    ENTITY_KEY_KOSTAL_RELAY_1,
    ENTITY_KEY_KOSTAL_RELAY_2,
    ENTITY_KEY_KOSTAL_RELAY_3,
    ENTITY_KEY_KOSTAL_RELAY_4,
    INVERTER_TYPE_KOSTAL,
    INVERTER_TYPE_GROWATT,
    ENTITY_KEY_GROWATT_REMOTE_POWER,
    ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE,
    ENTITY_KEY_GRID_IMPORT_HOURLY,
    ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY,
    ENTITY_KEY_BATTERY_DISCHARGE_HOURLY,
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL,
    ENTITY_KEY_SEED_PURCHASE_PRICE_REAL_WITHOUT_PV,
    ENTITY_KEY_SEED_BATTERY_GRID_CHARGE_SUM,
    ENTITY_KEY_SEED_BATTERY_GRID_DISCHARGE_SUM,
    DEPENDENCY_SOLCAST_SOLAR,
    DEPENDENCY_STROMLIGNING,
    CHARGER_TYPE_INTEGRATION_DOMAINS,
    CHARGER_TYPE_NOT_INSTALLED,
    CHARGER_CONSUMPTION_SOURCE_TRANSLATION_KEYS,
    INVERTER_TYPE_INTEGRATION_DOMAINS,
    INVERTER_CORE_AUTO_DETECT_NAMES,
    CONF_INVERT_BATTERY_POWER,
    CONF_INVERT_GRID_POWER,
    CONF_INVERT_MAIN_METER_POWER,
    POWER_SIGN_OPTIONS,
    SIGN_INVERTED_PLATFORMS,
    SEGMENT_EV_CHARGING,
    SEGMENT_POOL,
    SEGMENT_PV_SURPLUS,
)

# Solar PV Plant entity-map fields (page 3): (entity_map key, unit of
# measurement, required). Keep in sync with PwM_PV_MIRROR_SENSORS in
# sensor.py. Not required when not every install has the value (e.g.
# PV2/PV3 power for a second/third PV string).
_SOLAR_PV_PLANT_FIELDS = [
    (ENTITY_KEY_BATTERY_SOC, "%", True),
    (ENTITY_KEY_BATTERY_PV_CHARGED, "kWh", True),
    (ENTITY_KEY_BATTERY_PV_DISCHARGED, "kWh", True),
    (ENTITY_KEY_BATTERY_POWER, "W", True),
    # Required (Kasper, 2026-09-28) -- data/battery_data.py needs it to
    # tell grid-charged SoC from PV-charged SoC.
    (ENTITY_KEY_BATTERY_GRID_CHARGED_DAY, "kWh", True),
    (ENTITY_KEY_PV1_POWER, "W", True),
    (ENTITY_KEY_PV2_POWER, "W", False),
    (ENTITY_KEY_PV3_POWER, "W", False),
    (ENTITY_KEY_PV_DIRECT_CONSUMPTION, "W", True),
    (ENTITY_KEY_PV_TOTAL_CONSUMPTION, "kWh", True),
    (ENTITY_KEY_GRID_POWER, "W", True),
    # Issue #152: optional, only for Grid purchase cost.
    (ENTITY_KEY_MAIN_METER_POWER, "W", False),
    (ENTITY_KEY_PV_FORECAST_TODAY, "kWh", True),
    (ENTITY_KEY_PV_FORECAST_TOMORROW, "kWh", True),
    # Hub value (Stromligning spot price) -- lives here rather than a
    # dedicated page.
    (ENTITY_KEY_SPOT_ELECTRICITY_PRICE, "kr/kWh", True),
    # Consumption tracking -- required (Kasper's call: every install
    # should have this wired up from the start). Read by
    # data/consumption_data.py from Recorder; must be a raw,
    # ever-increasing counter with a state_class (so Home Assistant keeps
    # long-term statistics for it), not a Daily Utility Meter helper.
    (ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL, "kWh", True),
    # Optional -- not every install has a phase-current meter on the main
    # fuse. Left empty, data/battery_charge_level.py reads each as 0 (the
    # same fallback Node-RED's own "parseFloat(...) || 0" already used).
    (ENTITY_KEY_MAIN_FUSE_LOAD_L1, "A", False),
    (ENTITY_KEY_MAIN_FUSE_LOAD_L2, "A", False),
    (ENTITY_KEY_MAIN_FUSE_LOAD_L3, "A", False),
    # Optional, no unit -- a boolean entity (input_boolean/switch/binary_
    # sensor), not a sensor with a unit of measurement. "" here is never
    # looked up through _FIELD_UNIT_BY_KEY/_entity_picker -- the group
    # loop below special-cases this one key to use _boolean_entity_picker
    # instead. See const.py's own docstring for what this field is for.
    (ENTITY_KEY_SELL_FORCE_OVERRIDE, "", False),
    # Issue #125: Kostal control -- optional, no unit; picked by domain
    # (_DOMAIN_PICKER_FIELDS), only shown for a Kostal (_GROUP_SHOWN_FOR).
    (ENTITY_KEY_KOSTAL_MIN_SOC, "", False),
    (ENTITY_KEY_KOSTAL_USAGE_MODE, "", False),
    (ENTITY_KEY_KOSTAL_RELAY_1, "", False),
    (ENTITY_KEY_KOSTAL_RELAY_2, "", False),
    (ENTITY_KEY_KOSTAL_RELAY_3, "", False),
    (ENTITY_KEY_KOSTAL_RELAY_4, "", False),
    # Issue #126: Growatt control -- optional, only shown for a Growatt.
    (ENTITY_KEY_GROWATT_REMOTE_POWER, "", False),
    # Savings tracking (data/savings_data.py) -- entirely optional, see
    # const.py's own docstring above these keys. ENTITY_KEY_SPOT_
    # ELECTRICITY_PRICE above doubles as the "reel" price here too.
    (ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE, "kr/kWh", False),
    (ENTITY_KEY_GRID_IMPORT_HOURLY, "kWh", False),
    (ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY, "kWh", False),
    (ENTITY_KEY_BATTERY_DISCHARGE_HOURLY, "kWh", False),
    # Seed fields (DKK) -- see const.py's own docstring above these keys
    # for what they're for and when they're read.
    (ENTITY_KEY_SEED_PURCHASE_PRICE_REAL, "DKK", False),
    (ENTITY_KEY_SEED_PURCHASE_PRICE_REAL_WITHOUT_PV, "DKK", False),
    (ENTITY_KEY_SEED_BATTERY_GRID_CHARGE_SUM, "DKK", False),
    (ENTITY_KEY_SEED_BATTERY_GRID_DISCHARGE_SUM, "DKK", False),
]

# Unit of measurement for each field above, by entity_map key.
_FIELD_UNIT_BY_KEY: dict[str, str] = {
    key: unit for key, unit, _required in _SOLAR_PV_PLANT_FIELDS
}

# Visual grouping for the Solar PV Plant page -- cosmetic only (see
# `section()` in async_step_solar_pv_plant), doesn't change the entity
# map's shape or any field's required-ness. Each entry is (group_key,
# collapsed_by_default, [entity_map keys in this group]). Every key in
# _SOLAR_PV_PLANT_FIELDS must appear in exactly one group. List order is
# display order.
#
# The first three groups used to be one "core" group (plus a separate
# "consumption" group at the very bottom, after Solar forecast and
# Stromligning). Split by what the value measures instead (Kasper,
# 2026-09-27): the property's own consumption now sits with grid/PV
# consumption rather than below the two external-integration groups.
# "Core fields" elsewhere in this file / const.py
# (INVERTER_CORE_AUTO_DETECT_NAMES) still means the inverter-sourced fields
# -- they now just span these three groups, and include Total property
# consumption (Kostal Plenticore only so far, see const.py). Renaming
# group keys is safe for existing installs: they
# only exist in the form, the stored entity map is flat.
_SOLAR_PV_PLANT_GROUPS: list[tuple[str, bool, list[str]]] = [
    (
        "battery",
        False,
        [
            ENTITY_KEY_BATTERY_SOC,
            ENTITY_KEY_BATTERY_PV_CHARGED,
            ENTITY_KEY_BATTERY_PV_DISCHARGED,
            ENTITY_KEY_BATTERY_POWER,
            # Not an entity_map field -- a checkbox, see POWER_SIGN_OPTIONS
            # in const.py. Special-cased like CONF_ELECTRICITY_PRICE_SURCHARGE.
            CONF_INVERT_BATTERY_POWER,
            ENTITY_KEY_BATTERY_GRID_CHARGED_DAY,
        ],
    ),
    (
        "pv_production",
        False,
        [
            ENTITY_KEY_PV1_POWER,
            ENTITY_KEY_PV2_POWER,
            ENTITY_KEY_PV3_POWER,
        ],
    ),
    (
        "grid_consumption",
        False,
        [
            ENTITY_KEY_GRID_POWER,
            CONF_INVERT_GRID_POWER,
            ENTITY_KEY_MAIN_METER_POWER,
            CONF_INVERT_MAIN_METER_POWER,
            ENTITY_KEY_PV_DIRECT_CONSUMPTION,
            ENTITY_KEY_PV_TOTAL_CONSUMPTION,
            ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL,
        ],
    ),
    (
        "solar_forecast",
        False,
        [
            ENTITY_KEY_PV_FORECAST_TODAY,
            ENTITY_KEY_PV_FORECAST_TOMORROW,
        ],
    ),
    (
        "stromligning",
        False,
        [
            ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
            # Not an entity_map field -- a plain number, not an entity to
            # pick (see CONF_ELECTRICITY_PRICE_SURCHARGE's own docstring
            # in const.py). Special-cased below in the group_schema_dict
            # loop and in the submit-handling, same treatment as
            # ENTITY_KEY_SELL_FORCE_OVERRIDE's boolean picker.
            CONF_ELECTRICITY_PRICE_SURCHARGE,
        ],
    ),
    (
        "main_fuse",
        True,  # collapsed by default -- optional, most installs skip it
        [
            ENTITY_KEY_MAIN_FUSE_LOAD_L1,
            ENTITY_KEY_MAIN_FUSE_LOAD_L2,
            ENTITY_KEY_MAIN_FUSE_LOAD_L3,
        ],
    ),
    (
        "sell_override",
        True,  # collapsed by default -- most installs leave this unset
        [
            ENTITY_KEY_SELL_FORCE_OVERRIDE,
        ],
    ),
    (
        "kostal_control",
        True,  # collapsed by default -- only used with "Inverter control"
        [
            ENTITY_KEY_KOSTAL_MIN_SOC,
            ENTITY_KEY_KOSTAL_USAGE_MODE,
            ENTITY_KEY_KOSTAL_RELAY_1,
            ENTITY_KEY_KOSTAL_RELAY_2,
            ENTITY_KEY_KOSTAL_RELAY_3,
            ENTITY_KEY_KOSTAL_RELAY_4,
        ],
    ),
    (
        "growatt_control",
        True,  # collapsed by default -- only used with "Inverter control"
        [
            ENTITY_KEY_GROWATT_REMOTE_POWER,
        ],
    ),
    (
        "savings_data",
        True,  # collapsed by default -- entirely optional feature
        [
            ENTITY_KEY_ELECTRICITY_TAX_FULL_RATE,
            ENTITY_KEY_GRID_IMPORT_HOURLY,
            ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY,
            ENTITY_KEY_BATTERY_DISCHARGE_HOURLY,
        ],
    ),
    (
        "savings_seed",
        True,  # collapsed by default -- a migration aid most installs
        # (anything not migrating from Claus's own Node-RED) will never
        # touch
        [
            ENTITY_KEY_SEED_PURCHASE_PRICE_REAL,
            ENTITY_KEY_SEED_PURCHASE_PRICE_REAL_WITHOUT_PV,
            ENTITY_KEY_SEED_BATTERY_GRID_CHARGE_SUM,
            ENTITY_KEY_SEED_BATTERY_GRID_DISCHARGE_SUM,
        ],
    ),
]

# Groups only shown for one inverter type (group_key -> inverter type).
# A hidden group's fields keep whatever they had -- switching inverter
# type and back doesn't lose the picks.
_GROUP_SHOWN_FOR: dict[str, str] = {
    "kostal_control": INVERTER_TYPE_KOSTAL,
    "growatt_control": INVERTER_TYPE_GROWATT,
}

# Fields that pick an entity of a given domain rather than a sensor with a
# unit (issue #125). Relays: any on/off entity -- usually a Shelly switch.
_DOMAIN_PICKER_FIELDS: dict[str, list[str]] = {
    ENTITY_KEY_KOSTAL_MIN_SOC: ["number"],
    ENTITY_KEY_KOSTAL_USAGE_MODE: ["select"],
    ENTITY_KEY_KOSTAL_RELAY_1: ["switch", "input_boolean"],
    ENTITY_KEY_KOSTAL_RELAY_2: ["switch", "input_boolean"],
    ENTITY_KEY_KOSTAL_RELAY_3: ["switch", "input_boolean"],
    ENTITY_KEY_KOSTAL_RELAY_4: ["switch", "input_boolean"],
    ENTITY_KEY_GROWATT_REMOTE_POWER: ["number"],
}

# Auto-detected default sources: entity_map key -> (integration domain,
# translation_key) for a field with one predictable real-world source, so
# it can be pre-filled instead of requiring a manual pick (see
# _auto_detect_entity_id). translation_key, not the display name, is
# matched -- stable across renames and locales. Solcast PV Forecast:
# sensor.solcast_pv_forecast_forecast_today/_tomorrow carry translation_key
# "total_kwh_forecast_today"/"total_kwh_forecast_tomorrow". Stromligning:
# sensor.stromligning_current_price_vat_2 carries translation_key
# "current_price_vat".
_AUTO_DETECT_SOURCES: dict[str, tuple[str, str]] = {
    ENTITY_KEY_PV_FORECAST_TODAY: (
        DEPENDENCY_SOLCAST_SOLAR,
        "total_kwh_forecast_today",
    ),
    ENTITY_KEY_PV_FORECAST_TOMORROW: (
        DEPENDENCY_SOLCAST_SOLAR,
        "total_kwh_forecast_tomorrow",
    ),
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE: (
        DEPENDENCY_STROMLIGNING,
        "current_price_vat",
    ),
}

# Display label for each auto-detectable Solar PV Plant field -- both
# _AUTO_DETECT_SOURCES above and INVERTER_CORE_AUTO_DETECT_NAMES (const.py)
# share this, for the {auto_filled_note} shown when _auto_filled_note()
# below has something to report.
_AUTO_DETECT_LABELS: dict[str, str] = {
    ENTITY_KEY_PV_FORECAST_TODAY: "PV forecast today",
    ENTITY_KEY_PV_FORECAST_TOMORROW: "PV forecast tomorrow",
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE: "Electricity price (incl. VAT)",
    ENTITY_KEY_BATTERY_SOC: "Battery SoC",
    ENTITY_KEY_BATTERY_PV_CHARGED: "Battery PV charged",
    ENTITY_KEY_BATTERY_PV_DISCHARGED: "Battery discharged",
    ENTITY_KEY_BATTERY_POWER: "Battery power",
    ENTITY_KEY_BATTERY_GRID_CHARGED_DAY: "Battery grid charged (day)",
    ENTITY_KEY_PV1_POWER: "PV1 power",
    ENTITY_KEY_PV2_POWER: "PV2 power",
    ENTITY_KEY_PV3_POWER: "PV3 power",
    ENTITY_KEY_PV_DIRECT_CONSUMPTION: "PV direct consumption",
    ENTITY_KEY_PV_TOTAL_CONSUMPTION: "PV total consumption",
    ENTITY_KEY_GRID_POWER: "Grid power",
    ENTITY_KEY_PROPERTY_CONSUMPTION_TOTAL: "Total property consumption",
    ENTITY_KEY_KOSTAL_MIN_SOC: "Inverter min SoC",
    ENTITY_KEY_KOSTAL_USAGE_MODE: "Battery charging usage mode",
    ENTITY_KEY_GROWATT_REMOTE_POWER: "Remote charge and discharge power",
}

LOGGER = logging.getLogger(__name__)

# Fixed visit order for the optional segment pages (3-5). "Solar PV Plant"
# isn't here -- mandatory, see PwMngtOptionsFlow.async_step_solar_pv_plant.
_SEGMENT_STEP_ORDER = [SEGMENT_EV_CHARGING, SEGMENT_POOL, SEGMENT_PV_SURPLUS]

# Charger id -> its "<id>_type" select description (PwM_EV_CONFIG_SELECTS in
# select.py), so the EV Charging page's type field can reuse the same
# options/default instead of duplicating them.
_CHARGER_TYPE_DESCRIPTIONS = {
    charger["id"]: next(
        d for d in PwM_EV_CONFIG_SELECTS if d.key == f"{charger['id']}_type"
    )
    for charger in CHARGERS
}

# The PV Inverter page's own "<id>_type"-style select description
# (PwM_PV_CONFIG_SELECTS in select.py) -- same idea as
# _CHARGER_TYPE_DESCRIPTIONS above, just a single fixed field instead of
# one per charger.
_PV_INVERTER_TYPE_DESCRIPTION = next(
    d for d in PwM_PV_CONFIG_SELECTS if d.key == "inverter_type"
)


# Issue #90: the savings counters are only read as counters by
# data/savings_data.py, never mirrored -- so PwMngt's own kWh counters
# (e.g. Energy import, for a Kostal that has no total grid-import counter)
# may be picked for them without making anything circular.
_OWN_ENTITIES_ALLOWED = {
    ENTITY_KEY_GRID_IMPORT_HOURLY,
    ENTITY_KEY_BATTERY_GRID_CHARGE_HOURLY,
    ENTITY_KEY_BATTERY_DISCHARGE_HOURLY,
}


def _entity_ids_by_unit(hass, unit: str, include_own: bool = False) -> list[str]:
    """Sensor entity_ids with the given unit of measurement, excluding
    PwMngt's own sensors (mirroring one of PwMngt's own would be
    circular) unless include_own.
    """
    registry = er.async_get(hass)
    entity_ids = []
    for state in hass.states.async_all("sensor"):
        if state.attributes.get("unit_of_measurement") != unit:
            continue
        entry = registry.async_get(state.entity_id)
        if not include_own and entry is not None and entry.platform == DOMAIN:
            continue
        entity_ids.append(state.entity_id)
    return sorted(entity_ids)


def _entity_picker(hass, unit: str, include_own: bool = False) -> selector.EntitySelector:
    """Entity picker restricted to sensors of the given unit."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            include_entities=_entity_ids_by_unit(hass, unit, include_own),
        )
    )


def _entity_ids_by_device_class(hass, device_class: str) -> list[str]:
    """Sensor entity_ids with the given device_class, excluding PwMngt's
    own sensors (mirroring one of PwMngt's own would be circular).

    Used instead of _entity_ids_by_unit for fields where the unit itself
    can vary by source integration (e.g. an energy counter reported in
    kWh by one Wallbox-style integration and Wh by another) -- matching
    on device_class covers both, a single fixed unit wouldn't.
    """
    registry = er.async_get(hass)
    entity_ids = []
    for state in hass.states.async_all("sensor"):
        if state.attributes.get("device_class") != device_class:
            continue
        entry = registry.async_get(state.entity_id)
        if entry is not None and entry.platform == DOMAIN:
            continue
        entity_ids.append(state.entity_id)
    return sorted(entity_ids)


def _boolean_entity_picker(hass) -> selector.EntitySelector:
    """Entity picker for ENTITY_KEY_SELL_FORCE_OVERRIDE -- a boolean-ish
    entity (input_boolean, switch, or binary_sensor) has no unit of
    measurement, so this can't use _entity_picker's unit filter the way
    every other Solar PV Plant field does. Not excluding PwMngt's own
    entities the way _entity_ids_by_unit/_by_device_class do -- PwMngt
    doesn't expose any boolean entity of its own that could be picked
    here by mistake."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(domain=["input_boolean", "switch", "binary_sensor"])
    )


def _energy_entity_picker(hass) -> selector.EntitySelector:
    """Entity picker restricted to sensors with device_class "energy" --
    used for each charger's consumption source entity (e.g. a Wallbox
    portal's "Added energy" sensor)."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            include_entities=_entity_ids_by_device_class(hass, "energy"),
        )
    )


def _auto_detect_entity_id(hass, platform: str, translation_key: str) -> str | None:
    """Find the single entity_id from `platform` whose translation_key
    matches, for pre-filling a field (see _AUTO_DETECT_SOURCES).

    Returns None unless exactly one match exists -- e.g. two Solcast
    installs for two rooftops would otherwise risk picking the wrong one.
    """
    registry = er.async_get(hass)
    matches = [
        entry.entity_id
        for entry in registry.entities.values()
        if entry.platform == platform and entry.translation_key == translation_key
    ]
    return matches[0] if len(matches) == 1 else None


def _auto_filled_note(labels: list[str]) -> str:
    """Build the {auto_filled_note} description_placeholders text for a
    step whose description ends with that placeholder (ev_charging_consumption,
    solar_pv_plant in strings.json/en.json) -- a short, visible callout
    for whichever field(s) auto-detect just filled in during *this*
    render, e.g. "Auto-filled: Charger2." or "Auto-filled: PV forecast
    today, Spot electricity price.".

    Deliberately not a per-field badge -- Home Assistant's options-flow
    forms don't support attaching dynamic text to one specific field,
    only to the step's own title/description via description_placeholders
    -- but naming the field(s) here is just as unambiguous with only one
    or two candidates per page.

    Deliberately not historical either: every call site only ever adds a
    label here at the exact moment a field was found empty and auto-detect
    filled it in -- never for a field that already held a value, whatever
    originally put it there (a previous auto-detect, or Kasper's own
    pick). Once that value is saved, the next render finds the field
    already non-empty, the auto-detect branch doesn't run, and the note
    naturally stops appearing on its own -- no separate "seen before"
    state to track or clear.

    Returns "" (not None) when nothing was auto-filled, since it's
    spliced directly onto the end of a description string in
    strings.json/en.json -- an empty string there leaves that string
    exactly as written, with no stray blank line.
    """
    if not labels:
        return ""
    return "\n\n✅ **Auto-filled:** " + ", ".join(labels) + "."


async def _derived_fields_note(hass, derivable_keys: set[str]) -> str:
    """The {derived_fields_note} for the Solar PV Plant page: a bold
    heading and a list of the fields PwMngt calculates itself on this
    install (Growatt Modbus, data/inverter_derived_data.py) -- the
    "leave empty" advice in each field's own help text was easy to miss
    (Claus, 2026-11-03). The heading comes from strings.json
    (options.step.solar_pv_plant.derived_fields_note) like any other
    user-facing text; "" when nothing is derivable, e.g. on Kostal."""
    if not derivable_keys:
        return ""
    translations = await async_get_translations(
        hass, hass.config.language, "options", [DOMAIN]
    )
    prefix = f"component.{DOMAIN}.options.step.solar_pv_plant."
    heading = translations.get(prefix + "derived_fields_note")
    if not heading:
        return ""
    labels = [
        _AUTO_DETECT_LABELS.get(key, key)
        for key, _unit, _required in _SOLAR_PV_PLANT_FIELDS
        if key in derivable_keys
    ]
    return "\n\n" + heading + "\n" + "".join(f"\n- {label}" for label in labels)


async def _kostal_schedule_note(hass, inverter_type: str) -> str:
    """The {kostal_schedule_note} for the Solar PV Plant page (Kostal
    only): a warning box at the top of the page that the inverter's weekly
    time-control schedule must block charging in every slot -- otherwise
    "Block charging" doesn't block anything, or charges from the grid
    (issue #125). Said in the Kostal group too, but a field's help text
    was easy to miss in Rene's test (2026-11-24); a field's help text
    can't be coloured, the page's description can (<ha-alert>). The text
    comes from strings.json (options.step.solar_pv_plant.
    kostal_schedule_note); "" for any other inverter."""
    if inverter_type != INVERTER_TYPE_KOSTAL:
        return ""
    translations = await async_get_translations(
        hass, hass.config.language, "options", [DOMAIN]
    )
    text = translations.get(f"component.{DOMAIN}.options.step.solar_pv_plant.kostal_schedule_note")
    if not text:
        return ""
    # Blank lines around the text, so the Markdown inside (bold) is still
    # parsed -- a line that starts with an HTML tag is otherwise kept as is.
    return f'\n\n<ha-alert alert-type="warning">\n\n{text}\n\n</ha-alert>'


async def _async_phone_options(hass: HomeAssistant, picked: list[str]) -> list[selector.SelectOptionDict]:
    """Issue #229: the phones to pick, the ones in use first (#231). A picked
    phone that is gone is still listed, or the form couldn't be submitted."""
    options = {
        phone["action"]: " · ".join(filter(None, (phone["name"], phone["model"], phone["user"])))
        for phone in await async_phone_list(hass)
    }
    options.update({action: action for action in picked if action not in options})
    return [selector.SelectOptionDict(value=action, label=name) for action, name in options.items()]


def _installed_charger_type_options(hass, options: list[str], current_value: str) -> list[str]:
    """Narrow a charger "type" select's static options (description.options
    in select.py's PwM_EV_CONFIG_SELECTS) down to what the EV Charging wizard
    page should actually offer to pick from.

    "Not installed" (and anything else not in
    CHARGER_TYPE_INTEGRATION_DOMAINS) always stays. A brand name like
    "Wallbox"/"Easee" only stays if that brand's own Home Assistant
    integration is actually configured here -- same
    hass.config_entries.async_entries() check _async_check_dependencies()
    in __init__.py uses for Solcast/Strømligning, just without raising a
    Repair for it (neither charger brand is required -- EV charging is an
    opt-in segment, and a user with neither installed just sees "Not
    installed").

    `current_value` is always kept too, even if its integration isn't
    installed (e.g. it was just uninstalled) -- otherwise the field's own
    default would point at an option no longer in its list.

    The select entity itself (select.<id>_type) is untouched by this --
    it keeps offering the full option list regardless; only what the
    wizard page presents is narrowed.
    """
    return [
        option
        for option in options
        if option == current_value
        or option not in CHARGER_TYPE_INTEGRATION_DOMAINS
        or hass.config_entries.async_entries(CHARGER_TYPE_INTEGRATION_DOMAINS[option])
    ]


def _power_sign_after_submit(
    shown_entity_id: str | None,
    shown_inverted: bool,
    submitted_entity_id: str | None,
    submitted_inverted: bool,
    platform_inverted: bool,
) -> bool:
    """The "invert sign" checkbox to save for one power field.

    The checkbox is only set from the source's integration when the page
    renders (a config flow can't react while the user picks), so picking a
    new entity by hand would otherwise keep the old entity's sign -- e.g.
    switching from Node-RED's already-flipped battery sensor to growatt_
    modbus' raw one (Claus, 2026-10-29). So: a new entity with the checkbox
    left as shown gets its own integration's sign; a checkbox the user
    changed always wins.
    """
    if submitted_entity_id != shown_entity_id and submitted_inverted == shown_inverted:
        return platform_inverted
    return submitted_inverted


def _installed_inverter_type_options(hass, options: list[str], current_value: str) -> list[str]:
    """Same idea as _installed_charger_type_options() just above, for the
    PV Inverter page's own "type" field -- narrows its static option list
    (PwM_PV_CONFIG_SELECTS's inverter_type description) down to the brand(s)
    actually installed, via INVERTER_TYPE_INTEGRATION_DOMAINS instead of
    CHARGER_TYPE_INTEGRATION_DOMAINS. Kept as its own function rather than
    generalizing the charger one -- matches how the rest of this file gives
    each concern (charger vs. inverter) its own small, obviously-named
    helper instead of one shared function threading a domains dict through.
    """
    return [
        option
        for option in options
        if option == current_value
        or option not in INVERTER_TYPE_INTEGRATION_DOMAINS
        or any(
            hass.config_entries.async_entries(domain)
            for domain in INVERTER_TYPE_INTEGRATION_DOMAINS[option]
        )
    ]


def _auto_detect_charger_consumption_entity(
    hass, charger_type: str, device_id: str
) -> str | None:
    """Find one charger's own "added energy" / "session energy" sensor,
    for pre-filling "consumption_source_entity" once both this charger's
    brand (its "type" field) and its physical device (its
    "charging_device_id" field) are already known -- see
    CHARGER_CONSUMPTION_SOURCE_TRANSLATION_KEYS in const.py for the
    (platform, translation_key) each brand matches on, and why.

    Deliberately scoped to one already-known device_id rather than
    searching the whole registry like _auto_detect_entity_id does for the
    Solar PV Plant page -- a house with two Wallbox chargers would
    otherwise have two "added_energy" sensors with no way to tell them
    apart by translation_key alone. Narrowing to this charger's own
    device_id first is what makes a plain translation_key match safe here.

    Returns None if the brand isn't one CHARGER_CONSUMPTION_SOURCE_TRANSLATION_KEYS
    recognizes (e.g. "Not installed"), no device is picked yet, or the
    device doesn't have exactly one matching sensor.
    """
    if not device_id or charger_type not in CHARGER_CONSUMPTION_SOURCE_TRANSLATION_KEYS:
        return None
    platform, translation_key = CHARGER_CONSUMPTION_SOURCE_TRANSLATION_KEYS[charger_type]
    registry = er.async_get(hass)
    matches = [
        entry.entity_id
        for entry in registry.entities.values()
        if entry.device_id == device_id
        and entry.platform == platform
        and entry.translation_key == translation_key
    ]
    return matches[0] if len(matches) == 1 else None



class PwMngtOptionsFlow(config_entries.OptionsFlow):
    """PwMngt options flow -- a multi-page wizard.

    self.config_entry comes from Home Assistant's OptionsFlow base class
    -- do not set it manually in __init__, that causes a 500 error on
    newer HA versions.

    Page 1 (async_step_init): which optional segments are enabled. No
    "name" field -- that's set once at initial setup
    (PwMngtConfigFlow.async_step_user). "Solar PV Plant" is mandatory, not
    a toggle; EV Charging / Pool / PV Surplus are the opt-in segments.
    Page 2 (async_step_pv_inverter): which inverter brand the Solar PV
    Plant uses, if any -- also mandatory/always visited, and always
    visited right before page 3 for the same reason EV Charging's own
    type/device page comes before its consumption page (see that page's
    docstring): page 3's auto-detect needs this already saved, not just
    typed into a still-open form.
    Page 3 (async_step_solar_pv_plant): the Solar PV Plant entity map.
    Always visited.
    Pages 4-6 (async_step_ev_charging / _pool / _pv_surplus): one per
    optional segment enabled on page 1. Scaffolding -- no fields yet
    (EV Charging itself splits further into its own two pages, see that
    method's docstring).

    Each page's picks are saved into the config entry's options as soon as
    it's submitted (see _save_progress), not only at the end of the
    wizard.
    """

    def __init__(self) -> None:
        super().__init__()
        # Collected across pages, written out as the final options dict
        # once the wizard reaches the end (see _finish and _save_progress).
        self._data: dict[str, Any] = {}
        # Optional segment steps still left to show, in fixed order.
        self._pending_segments: list[str] = []

    def _collected_options(self) -> dict[str, Any]:
        """The full options dict: what's been collected so far, and for a
        field not yet touched this session, the existing options. Used both
        while the wizard runs and when it finishes -- an options flow's
        async_create_entry() replaces the options wholesale, so a key left
        out there is lost (the "invert sign" checkboxes were, until
        2026-10-29)."""
        options = {
            CONF_SEGMENTS: self._data.get(
                CONF_SEGMENTS,
                list(self.config_entry.options.get(CONF_SEGMENTS, [])),
            ),
            CONF_ENTITY_MAP: self._data.get(
                CONF_ENTITY_MAP,
                dict(self.config_entry.options.get(CONF_ENTITY_MAP, {})),
            ),
            CONF_ELECTRICITY_PRICE_SURCHARGE: self._data.get(
                CONF_ELECTRICITY_PRICE_SURCHARGE,
                self.config_entry.options.get(CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0),
            ),
            **{
                option: self._data.get(
                    option, self.config_entry.options.get(option, False)
                )
                for option in POWER_SIGN_OPTIONS.values()
            },
        }
        # Issue #203: the chargers' picks -- left out until there are any,
        # so an installation from before #203 is still migrated.
        chargers = self._data.get(CONF_CHARGERS, self.config_entry.options.get(CONF_CHARGERS))
        if chargers is not None:
            options[CONF_CHARGERS] = chargers
        # Issue #229: left out until the user has chosen (picked_phones()).
        targets = self._data.get(CONF_NOTIFY_TARGETS, picked_phones(self.config_entry))
        if targets is not None:
            options[CONF_NOTIFY_TARGETS] = targets
        return options

    def _save_progress(self) -> None:
        """Persist what's been collected so far into the config entry's
        options immediately, not only once the wizard finishes -- so
        leaving it partway through doesn't lose progress.
        """
        self.hass.config_entries.async_update_entry(
            self.config_entry, options=self._collected_options()
        )

    @callback
    def _do_update(self, _now=None) -> None:
        """Reload after settings change. Through Home Assistant, never by
        calling async_unload_entry()/async_setup_entry() directly: only its
        own reload runs the entry's async_on_unload() callbacks, which stop
        the battery control's timers and listeners -- without them, every
        finished wizard left another set running until a restart."""
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    async def async_step_init(self, user_input: Any | None = None):
        """Page 1: which optional segments are enabled."""

        errors = {}
        if user_input is not None and "base" not in errors:
            selected_segments = [
                segment
                for segment in _SEGMENT_STEP_ORDER
                if user_input.get(segment)
            ]
            self._data[CONF_SEGMENTS] = selected_segments
            self._pending_segments = list(selected_segments)
            self._save_progress()
            return await self.async_step_pv_inverter()

        current_segments = self.config_entry.options.get(CONF_SEGMENTS, [])
        schema = vol.Schema(
            {
                # "Solar PV Plant" isn't a choice here -- mandatory,
                # configured on page 3 (after page 2's Inverter pick).
                # Helper text for each toggle is in strings.json ->
                # options.step.init.data_description.
                vol.Optional(
                    SEGMENT_EV_CHARGING,
                    default=SEGMENT_EV_CHARGING in current_segments,
                ): selector.BooleanSelector(),
                vol.Optional(
                    SEGMENT_POOL,
                    default=SEGMENT_POOL in current_segments,
                ): selector.BooleanSelector(),
                vol.Optional(
                    SEGMENT_PV_SURPLUS,
                    default=SEGMENT_PV_SURPLUS in current_segments,
                ): selector.BooleanSelector(),
            }
        )

        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_pv_inverter(self, user_input: Any | None = None):
        """Page 2: which inverter brand the Solar PV Plant uses, if any --
        mandatory/always visited, like Solar PV Plant itself (page 3), not
        one of the opt-in segments from page 1.

        Convenience mirror of a persistent entity, exactly the same
        pattern as EV Charging's own type field (async_step_ev_charging,
        see its docstring for the full reasoning) -- this field mirrors
        select.<id>_pv_inverter_type (PwM_PV_CONFIG_SELECTS in select.py);
        it is not itself stored in the config entry's options.

        Split onto its own page for the exact same reason EV Charging's
        type/device page is split from its consumption page: Home
        Assistant's options-flow pages are static per render, so page 3's
        own auto-detect (driven by INVERTER_CORE_AUTO_DETECT_NAMES, see
        find_entity_by_name) needs this pick already *saved*, not
        just typed into a still-open form. Submitting this page saves the
        pick via a blocking service call first, then moves straight into a
        fresh render of async_step_solar_pv_plant that reads it
        immediately -- so the Core group's fields (Battery SoC, Battery
        power, DC/PV string power, consumption, grid power) can auto-fill
        the very first time through the wizard, not just on a revisit.

        The dropdown is narrowed to the brand(s) actually installed in
        this Home Assistant (plus "Not installed" and whatever's
        currently set) -- see _installed_inverter_type_options(), same
        idea as the EV Charging type field's own
        _installed_charger_type_options().
        """
        if user_input is not None:
            entity_id = self._pv_inverter_type_entity_id()
            if entity_id is not None:
                await self.hass.services.async_call(
                    "select",
                    "select_option",
                    {
                        "entity_id": entity_id,
                        "option": user_input.get(
                            "inverter_type", _PV_INVERTER_TYPE_DESCRIPTION.default_option
                        ),
                    },
                    blocking=True,
                )
            # Not _advance() -- Solar PV Plant (page 3) is next regardless
            # of which segments are enabled, same as page 1 always going
            # to this page rather than into _pending_segments.
            return await self.async_step_solar_pv_plant()

        current_value = self._pv_inverter_type_current_value()
        schema = vol.Schema(
            {
                vol.Optional("inverter_type"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_installed_inverter_type_options(
                            self.hass,
                            _PV_INVERTER_TYPE_DESCRIPTION.options,
                            current_value,
                        ),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="pv_inverter",
            data_schema=self.add_suggested_values_to_schema(
                schema, {"inverter_type": current_value}
            ),
        )

    def _pv_inverter_type_entity_id(self) -> str | None:
        """entity_id of the PV device's "inverter_type" select entity
        (PwM_PV_CONFIG_SELECTS in select.py), or None if the select
        platform hasn't registered it yet."""
        registry = er.async_get(self.hass)
        return registry.async_get_entity_id(
            "select", DOMAIN, f"{self.config_entry.entry_id}_pv_inverter_type"
        )

    def _pv_inverter_type_current_value(self) -> str:
        """Current value of that select entity, for pre-filling the field
        and for driving async_step_solar_pv_plant's auto-detect below --
        the description's own default if it doesn't exist yet or has no
        value."""
        entity_id = self._pv_inverter_type_entity_id()
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in ("unknown", "unavailable"):
            return _PV_INVERTER_TYPE_DESCRIPTION.default_option
        return state.state

    async def async_step_solar_pv_plant(self, user_input: Any | None = None):
        """Page 3: Solar PV Plant entity map (mandatory page; not every
        field is required, see _SOLAR_PV_PLANT_FIELDS).

        Each field is an entity picker filtered to the value's unit of
        measurement. Helper text is in strings.json's data_description.

        A few fields (PV forecast today/tomorrow, spot electricity price)
        get pre-filled automatically if their one known source integration
        is installed and unambiguous -- see _AUTO_DETECT_SOURCES. The
        Core group's fields (Battery SoC, Battery power, DC/PV string
        power, consumption, grid power) get the same treatment from
        whichever inverter brand was picked on page 2 -- see
        INVERTER_CORE_AUTO_DETECT_NAMES and find_entity_by_name().
        Both mechanisms share this page's single {auto_filled_note}. The
        user can still pick something else; an existing pick is never
        overwritten.

        Fields are visually split into collapsible sections (see
        _SOLAR_PV_PLANT_GROUPS) via Home Assistant's `section()` form
        helper -- display-only, doesn't change the entity map. Each
        section's picks come back as a nested dict under the group's key,
        flattened at the top of the submit-handling below.

        Every field is pre-filled via description={"suggested_value":
        ...} (self.add_suggested_values_to_schema), not default= -- see
        async_step_ev_charging's docstring for the full reasoning (a
        plain default= makes Home Assistant's EntitySelector reject the
        field being cleared back to empty). Fixed here for the same
        reason it was fixed there, even though this page hadn't actually
        hit it yet (PV2/PV3 were the only optional fields, and nobody
        without a second/third string would have set one) -- and it's
        what makes clearing one of the auto-detected fields (PV forecast
        today/tomorrow, spot electricity price, and now the Core group,
        see INVERTER_CORE_AUTO_DETECT_NAMES) and submitting a real way to
        ask for it to be re-derived: the cleared field is saved as None
        in the entity map, so the auto-detect loop below finds it unset
        again on the next render, same as if it had never been picked.

        For a field inside one of this page's section()s specifically,
        the suggested_values dict handed to add_suggested_values_to_schema
        has to be nested under that section's own group_key (see the
        comment right above where it's built below) -- add_suggested_values_to_schema
        only recurses into a section when the section's own key is present
        in what it's given, then passes THAT key's value down as the
        nested call's suggested_values. A flat dict keyed straight by
        field name silently never matches any section's key, so nothing
        inside a section ever gets pre-filled -- this used to be a flat
        dict here, which is exactly why Kasper saw every field on this
        page (not just the new Inverter-driven ones) come back blank on
        every visit, independent of whether it already had a real,
        intact entity_map value (confirmed live: it did).

        Whichever of those three gets auto-detected on THIS render shows
        up right in the page's own description, via description_placeholders
        -- see _auto_filled_note()'s docstring for why that's the
        mechanism (Home Assistant has no per-field equivalent) and why it
        never lingers once a field's value is actually saved.
        """
        errors: dict[str, str] = {}
        values = dict(self.config_entry.options.get(CONF_ENTITY_MAP, {}))
        # Not an entity_map value -- stuffed into `values` only so the
        # group-suggested-value loop below shows it back like any other
        # field in its section (see CONF_ELECTRICITY_PRICE_SURCHARGE's own
        # docstring in const.py). Left out of `values` entirely when it's
        # exactly 0 (the "not set" default) -- same as every other field
        # here, which only gets a suggested_value when it has one to show.
        _current_surcharge = self.config_entry.options.get(
            CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0
        )
        if _current_surcharge:
            values[CONF_ELECTRICITY_PRICE_SURCHARGE] = _current_surcharge

        # Pre-fill fields the user hasn't picked yet (see
        # _AUTO_DETECT_SOURCES) -- never overrides an existing pick. Also
        # collects which ones, for the description's {auto_filled_note}
        # (_auto_filled_note()) below.
        auto_filled_labels: list[str] = []
        for key, (platform, translation_key) in _AUTO_DETECT_SOURCES.items():
            if not values.get(key):
                detected = _auto_detect_entity_id(self.hass, platform, translation_key)
                if detected:
                    values[key] = detected
                    auto_filled_labels.append(_AUTO_DETECT_LABELS.get(key, key))

        # Same idea, for the Core group -- driven by whichever inverter
        # brand was picked on page 2 (async_step_pv_inverter), just saved
        # by the time this page renders. A brand not in
        # INVERTER_CORE_AUTO_DETECT_NAMES ("Not installed", or a brand with
        # no entry at all) simply contributes nothing here.
        inverter_type = self._pv_inverter_type_current_value()
        auto_filled_keys: set[str] = set()
        for platform, names in INVERTER_CORE_AUTO_DETECT_NAMES.get(
            inverter_type, {}
        ).items():
            for key, name in names.items():
                if not values.get(key):
                    detected = find_entity_by_name(self.hass, platform, name)
                    if detected:
                        values[key] = detected
                        auto_filled_keys.add(key)
                        auto_filled_labels.append(_AUTO_DETECT_LABELS.get(key, key))

        # The "invert sign" checkboxes (POWER_SIGN_OPTIONS in const.py):
        # the saved choice -- unless the power field was just auto-filled
        # or the option was never saved, then whatever the source's own
        # integration needs (SIGN_INVERTED_PLATFORMS).
        for key, option in POWER_SIGN_OPTIONS.items():
            stored = self.config_entry.options.get(option)
            if stored is None or key in auto_filled_keys:
                values[option] = (
                    entity_platform(self.hass, values.get(key)) in SIGN_INVERTED_PLATFORMS[key]
                )
            else:
                values[option] = stored

        # Fields PwMngt can calculate itself on this install (Growatt
        # Modbus, see data/inverter_derived_data.py) aren't required --
        # left empty, the calculated value is used.
        derivable_keys = derivable_entity_map_keys(self.hass)

        # Issue #125: groups for another inverter type aren't shown.
        shown_groups = [
            (group_key, collapsed, field_keys)
            for group_key, collapsed, field_keys in _SOLAR_PV_PLANT_GROUPS
            if _GROUP_SHOWN_FOR.get(group_key, inverter_type) == inverter_type
        ]
        hidden_keys = {
            key
            for group_key, _collapsed, field_keys in _SOLAR_PV_PLANT_GROUPS
            if (group_key, _collapsed, field_keys) not in shown_groups
            for key in field_keys
        }

        if user_input is not None:
            # Flatten each section's nested dict (keyed by group_key) back
            # into one flat dict.
            flat_input: dict[str, Any] = {}
            for group_key, _collapsed, _field_keys in _SOLAR_PV_PLANT_GROUPS:
                flat_input.update(user_input.get(group_key) or {})

            # An unticked checkbox may be left out of the input entirely.
            submitted_signs = {
                option: _power_sign_after_submit(
                    shown_entity_id=values.get(key),
                    shown_inverted=bool(values.get(option)),
                    submitted_entity_id=flat_input.get(key),
                    submitted_inverted=bool(flat_input.get(option)),
                    platform_inverted=entity_platform(self.hass, flat_input.get(key))
                    in SIGN_INVERTED_PLATFORMS[key],
                )
                for key, option in POWER_SIGN_OPTIONS.items()
            }

            values.update(flat_input)
            values.update(submitted_signs)
            errors = {
                key: "required"
                for key, _unit, required in _SOLAR_PV_PLANT_FIELDS
                if required and key not in derivable_keys and not flat_input.get(key)
            }
            if errors:
                # Home Assistant doesn't render a field-specific error for a
                # field inside a section, so "base" (a banner at the top
                # of the page) is set too -- the only visible signal the
                # user gets. No field in the collapsed section is
                # required, so the missing one is always already visible.
                errors["base"] = "required_in_section"
            else:
                entity_map = dict(self.config_entry.options.get(CONF_ENTITY_MAP, {}))
                for key, _unit, _required in _SOLAR_PV_PLANT_FIELDS:
                    if key in hidden_keys:
                        continue
                    entity_map[key] = flat_input.get(key) or None
                self._data[CONF_ENTITY_MAP] = entity_map
                # Not an entity_map field -- see CONF_ELECTRICITY_PRICE_
                # SURCHARGE's own docstring in const.py. A cleared/blank
                # field comes back as None from NumberSelector, same as
                # every entity_map field above; "or 0.0" turns that back
                # into the "no surcharge" default rather than storing None.
                self._data[CONF_ELECTRICITY_PRICE_SURCHARGE] = (
                    flat_input.get(CONF_ELECTRICITY_PRICE_SURCHARGE) or 0.0
                )
                self._data.update(submitted_signs)
                self._save_progress()
                return await self._advance()

        schema_dict: dict[Any, Any] = {}
        # Nested by group_key, NOT flat -- add_suggested_values_to_schema's
        # own recursion into a section() only triggers when the section's
        # *own* key is present in the suggested_values dict handed to it,
        # and it then passes that key's value (a dict) down as the nested
        # call's own suggested_values (see homeassistant/data_entry_flow.py:
        # "if ... isinstance(val, section) and key in suggested_values:
        # ... add_suggested_values_to_schema(new_val.schema,
        # suggested_values[key])"). A flat dict keyed straight by field name
        # (e.g. {"battery_soc": "sensor...."}) -- what this used to build --
        # never has a group key ("battery"/"solar_forecast"/...) as a key, so that
        # check was always false and no section's fields ever got a
        # suggested_value: confirmed live via the options flow's own raw
        # JSON (fetched directly through Home Assistant's REST API,
        # bypassing the frontend) on 2026-09-27, both for a manually-picked
        # field and for a freshly auto-detected one -- neither carried a
        # "description" key at all. This is what Kasper actually hit: every
        # field on this page has shown as blank on every visit since the
        # suggested_value fix was applied here, regardless of the Inverter
        # feature -- his existing entity_map picks were never actually
        # lost (the live mirror sensors kept reading them fine the whole
        # time), the wizard just couldn't show them back to him.
        suggested_values: dict[str, dict[str, str]] = {}
        for group_key, collapsed, field_keys in shown_groups:
            group_schema_dict: dict[Any, Any] = {}
            group_suggested: dict[str, str] = {}
            for key in field_keys:
                if key == ENTITY_KEY_SELL_FORCE_OVERRIDE:
                    group_schema_dict[vol.Optional(key)] = _boolean_entity_picker(self.hass)
                elif key in _DOMAIN_PICKER_FIELDS:
                    group_schema_dict[vol.Optional(key)] = selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=_DOMAIN_PICKER_FIELDS[key])
                    )
                elif key == CONF_ELECTRICITY_PRICE_SURCHARGE:
                    # A plain number, not an entity to pick -- see that
                    # constant's own docstring in const.py.
                    group_schema_dict[vol.Optional(key)] = selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            mode=selector.NumberSelectorMode.BOX,
                            step=0.01,
                            unit_of_measurement="kr/kWh",
                        )
                    )
                elif key in POWER_SIGN_OPTIONS.values():
                    # An explicit default, not only a suggested value: a
                    # checkbox must show its real state, ticked or not.
                    group_schema_dict[
                        vol.Optional(key, default=bool(values.get(key)))
                    ] = selector.BooleanSelector()
                else:
                    group_schema_dict[vol.Optional(key)] = _entity_picker(
                        self.hass, _FIELD_UNIT_BY_KEY[key], key in _OWN_ENTITIES_ALLOWED
                    )
                if values.get(key):
                    group_suggested[key] = values[key]
            if group_suggested:
                suggested_values[group_key] = group_suggested
            schema_dict[vol.Required(group_key)] = section(
                vol.Schema(group_schema_dict), SectionConfig(collapsed=collapsed)
            )
        schema = self.add_suggested_values_to_schema(
            vol.Schema(schema_dict), suggested_values
        )

        return self.async_show_form(
            step_id="solar_pv_plant",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "auto_filled_note": _auto_filled_note(auto_filled_labels),
                "derived_fields_note": await _derived_fields_note(self.hass, derivable_keys),
                "kostal_schedule_note": await _kostal_schedule_note(self.hass, inverter_type),
            },
        )

    async def async_step_ev_charging(self, user_input: Any | None = None):
        """Page 4a: EV Charging -- type and physical device, per charger:
        Charger1 type, Charger1 device, Charger2 type, Charger2 device.

        Kasper's fix for a real problem the old single-page version had:
        the consumption-source field's auto-detect (see
        async_step_ev_charging_consumption below) needs this charger's
        type and device already *saved*, not just typed into a
        still-open form -- Home Assistant's options-flow pages are
        static per render, nothing on a page can react to another field
        on that same still-open page. On one combined page, that meant
        picking a device and hitting Submit would only pre-fill
        consumption the *next* time you opened the page -- in practice,
        going through the wizard once left it blank, which read as
        broken rather than "revisit later". Splitting type+device onto
        their own page fixes that for real: submitting THIS page saves
        type+device via service calls first, and moving to the next
        step is a genuinely fresh render of a *different* page, which
        reads that just-saved state immediately -- so
        ev_charging_consumption's auto-detect now works the very first
        time through, no revisit needed. (Splitting the other way, one
        page per charger instead of one page per field-group, wouldn't
        have fixed this -- each charger's own type+device+consumption
        would still sit together on one static render.)

        Issue #203: both picks are stored in the config entry's options
        (CONF_CHARGERS), which decide which chargers exist after the
        reload at the end of the wizard. Their entities -- select.<id>_type
        on PwM EV and text.<id>_charging_device_id -- show them, and are
        written through a service call too when they exist already.

        Both fields are always shown, for every charger, regardless of
        its type: the type is picked on this same page. Filling in the
        device field for a "Not installed" charger just has no effect.

        The type field's own dropdown is narrowed to the brand(s)
        actually installed in this Home Assistant (plus "Not installed"
        and whatever the charger is currently set to) -- see
        _installed_charger_type_options(). The underlying select entity
        (select.<id>_type) keeps its full static option list regardless;
        only what this wizard page offers to pick is narrowed, so a
        user without the Wallbox or Easee integration can't pick a brand
        he doesn't have.

        The device field, right below type, is a DeviceSelector filtered
        to devices from either brand's own integration (see
        CHARGER_TYPE_INTEGRATION_DOMAINS in const.py) -- the user picks
        by device name, same as anywhere else in Home Assistant, but the
        value actually stored (in text.<id>_charging_device_id) is that
        device's registry ID, not its name -- see that entity's own
        description in text.py for why. This is what a later step needs
        to find this charger's own entities and call services on them;
        nothing reads it yet (ev_charging_consumption's auto-detect is
        the first thing that reads it, right below).

        Both fields (and every other picker in this options flow --
        async_step_ev_charging_consumption's consumption field,
        async_step_solar_pv_plant's entity pickers) are pre-filled via
        description={"suggested_value": ...} (self's
        add_suggested_values_to_schema, a FlowHandler builtin), never
        default=. Kasper hit the difference in practice: a plain
        vol.Optional(key, default=value) makes Home Assistant's frontend
        send that value right back whenever the field is cleared, so
        DeviceSelector's own validator rejects the empty string and
        Charger2's device could never be un-set once picked -- even
        though this field is meant to stay optional (a charger can be
        "Not installed"). suggested_value pre-fills the same way but is
        only ever a hint, never a fallback: clearing the picker (its
        "x", or backspacing it out) now genuinely omits the key from
        user_input, which every submit handler here already treated as
        "" via .get()'s default (or, for a required Solar PV Plant
        field, as the "required" error it always was). That in turn is
        what makes a field like "type" (which falls back to
        description.default_option, "Not installed", when unset) or a
        Solar PV Plant field with an _AUTO_DETECT_SOURCES entry
        re-derivable on demand: clear it, submit, and the cleared value
        persists as empty -- so the next render's own fallback/
        auto-detect logic (see _charger_type_current_value,
        _AUTO_DETECT_SOURCES) fills it back in, exactly as if it had
        never been set. Applied uniformly across the whole options flow
        for that reason, not just where a bug had already been hit --
        "type" itself was never stuck (a SelectSelector dropdown has no
        empty state to get stuck in), but it's built the same way as
        everything else now rather than being the one field still using
        default=.

        The same physical device can't be picked for two chargers: on
        submit, any charger whose device is already picked by an earlier
        charger (CHARGERS order) gets a "duplicate_charger_device" error
        on its own device field and nothing is saved. This is checked on
        submit rather than by hiding the device from the other chargers'
        pickers because an options-flow form is rendered once, server
        side -- the frontend never re-renders Charger2's picker when
        Charger1's changes -- and DeviceSelector can only filter by
        integration/manufacturer/model, not exclude specific device ids.
        On such an error the page re-renders with the user's just-
        submitted values as suggestions (not the saved ones), so no
        pick is lost while fixing it.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            seen_devices: set[str] = set()
            for charger in CHARGERS:
                device_key = f"{charger['id']}_device"
                device_id = user_input.get(device_key, "")
                if not device_id:
                    continue
                if device_id in seen_devices:
                    errors[device_key] = "duplicate_charger_device"
                seen_devices.add(device_id)

        if user_input is not None and not errors:
            for charger in CHARGERS:
                self._set_charger_value(charger, CHARGER_OPTION_TYPE, user_input[f"{charger['id']}_type"])
                self._set_charger_value(
                    charger, CHARGER_OPTION_DEVICE, user_input.get(f"{charger['id']}_device", "")
                )
            targets = user_input.get(CONF_NOTIFY_TARGETS, [])
            if targets or picked_phones(self.config_entry) is not None:
                self._data[CONF_NOTIFY_TARGETS] = targets
            # Issue #203: the picks go into the options; a charger that
            # exists already shows them at once through its entities below,
            # a new one gets them when its device is created at the reload
            # after the wizard.
            self._save_progress()
            for charger in CHARGERS:
                type_entity_id = self._charger_type_entity_id(charger)
                if type_entity_id is not None:
                    await self.hass.services.async_call(
                        "select",
                        "select_option",
                        {
                            "entity_id": type_entity_id,
                            "option": user_input[f"{charger['id']}_type"],
                        },
                        blocking=True,
                    )
                device_text_entity_id = self._charger_text_entity_id(
                    charger, "charging_device_id"
                )
                if device_text_entity_id is not None:
                    await self.hass.services.async_call(
                        "text",
                        "set_value",
                        {
                            "entity_id": device_text_entity_id,
                            "value": user_input.get(f"{charger['id']}_device", ""),
                        },
                        blocking=True,
                    )
            # Not _advance() -- the EV Charging segment isn't done yet,
            # its consumption-source page (3b) is next. Calling that step
            # method directly (rather than routing back through
            # _pending_segments) is what makes it a fresh render reading
            # the type/device values just saved above.
            return await self.async_step_ev_charging_consumption()

        schema_dict: dict[Any, Any] = {}
        suggested_values: dict[str, str] = {}
        for charger in CHARGERS:
            description = _CHARGER_TYPE_DESCRIPTIONS[charger["id"]]
            type_key = f"{charger['id']}_type"
            device_key = f"{charger['id']}_device"
            # Re-render after a validation error (user_input is only
            # non-None here when errors is non-empty): suggest what was
            # just submitted, not what's saved -- see docstring.
            if user_input is not None:
                current_type_value = user_input.get(
                    type_key
                ) or self._charger_type_current_value(charger)
                current_device_value = user_input.get(device_key, "")
            else:
                current_type_value = self._charger_type_current_value(charger)
                current_device_value = self._charger_text_current_value(
                    charger, "charging_device_id"
                )
            schema_dict[vol.Optional(type_key)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_installed_charger_type_options(
                        self.hass, description.options, current_type_value
                    ),
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
            # Always non-empty (falls back to description.default_option,
            # "Not installed") -- so unlike the device field below, this
            # always has a suggestion, and the submit handler's plain
            # user_input[type_key] (no .get()) stays safe.
            suggested_values[type_key] = current_type_value

            schema_dict[vol.Optional(device_key)] = selector.DeviceSelector(
                selector.DeviceSelectorConfig(
                    filter=[
                        {"integration": domain}
                        for domain in CHARGER_TYPE_INTEGRATION_DOMAINS.values()
                    ]
                )
            )
            if current_device_value:
                suggested_values[device_key] = current_device_value

        # Issue #229: who is told when a car doesn't charge as planned.
        targets = (
            user_input.get(CONF_NOTIFY_TARGETS, [])
            if user_input is not None
            else self._collected_options().get(CONF_NOTIFY_TARGETS, [])
        )
        schema_dict[vol.Optional(CONF_NOTIFY_TARGETS)] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=await _async_phone_options(self.hass, targets),
                multiple=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
        suggested_values[CONF_NOTIFY_TARGETS] = targets

        return self.async_show_form(
            step_id="ev_charging",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema_dict), suggested_values
            ),
            errors=errors,
        )

    async def async_step_ev_charging_consumption(self, user_input: Any | None = None):
        """Page 4b: EV Charging -- consumption source entity, per charger.

        Split off from type/device (page 4a, async_step_ev_charging) so
        this field's auto-detect can actually work the first time
        through the wizard -- see that method's docstring for the full
        reasoning on why the split itself is the fix. By the time this
        page renders, page 4a's submit handler has already saved
        type+device via blocking service calls, so
        _auto_detect_charger_consumption_entity() below always sees
        current state, never stale state from before this wizard run.

        Stored in the options like the page 4a fields (issue #203), and
        written to text.<id>_consumption_source_entity when the charger
        exists already.

        Only shown for chargers whose type (just saved by page 4a) is
        not "Not installed" -- unlike page 4a, whose fields are always
        shown because type is picked on that same page and the form
        can't react live, this page renders after type is saved, so it
        can hide what's irrelevant (Kasper, 2026-09-28). A hidden
        charger's saved consumption source is left untouched, not
        cleared, so switching its type back later doesn't lose the old
        pick. If no charger is installed at all, the page is skipped
        entirely and the flow moves on to the next segment.

        A searchable entity picker (like the Solar PV Plant page's
        fields), restricted to sensors with device_class "energy".
        Pre-filled via description={"suggested_value": ...}
        (add_suggested_values_to_schema), not default= -- same fix, and
        the same reason, as page 4a's device field: a plain default=
        makes the field impossible to clear once set (EntitySelector
        rejects the resulting "" instead of letting it through), which
        matters here because a charger can legitimately have no
        consumption source configured at all.

        If the field is still empty, it's auto-detected from this
        charger's type + device (both just saved by page 4a) -- see
        _auto_detect_charger_consumption_entity(), same idea as
        _AUTO_DETECT_SOURCES on the Solar PV Plant page. Never overrides
        an existing pick -- picking a different device later and
        revisiting this page won't silently replace a value Kasper
        already chose or corrected here.

        Whichever charger(s) get auto-detected on THIS render are named
        in the page's own description, via description_placeholders --
        see _auto_filled_note()'s docstring for why that's the mechanism
        (Home Assistant has no per-field equivalent) and why it never
        lingers once a value is actually saved.
        """
        # Chargers to show on this page -- see docstring. Computed before
        # the submit branch too, so a hidden charger's value is never
        # overwritten with "" just because it wasn't in the form.
        installed_chargers = [
            charger
            for charger in CHARGERS
            if self._charger_type_current_value(charger) != CHARGER_TYPE_NOT_INSTALLED
        ]
        if not installed_chargers:
            return await self._advance()

        if user_input is not None:
            for charger in installed_chargers:
                self._set_charger_value(
                    charger, CHARGER_OPTION_CONSUMPTION_SOURCE, user_input.get(charger["id"], "")
                )
            self._save_progress()
            for charger in installed_chargers:
                text_entity_id = self._charger_text_entity_id(
                    charger, "consumption_source_entity"
                )
                if text_entity_id is not None:
                    await self.hass.services.async_call(
                        "text",
                        "set_value",
                        {
                            "entity_id": text_entity_id,
                            "value": user_input.get(charger["id"], ""),
                        },
                        blocking=True,
                    )
            # The EV Charging segment is done now -- on to the next
            # enabled segment (or finish).
            return await self._advance()

        schema_dict: dict[Any, Any] = {}
        suggested_values: dict[str, str] = {}
        auto_filled_labels: list[str] = []
        for charger in installed_chargers:
            current_type_value = self._charger_type_current_value(charger)
            current_device_value = self._charger_text_current_value(
                charger, "charging_device_id"
            )
            current_consumption_value = self._charger_text_current_value(
                charger, "consumption_source_entity"
            )
            if not current_consumption_value:
                detected = _auto_detect_charger_consumption_entity(
                    self.hass, current_type_value, current_device_value
                )
                if detected:
                    current_consumption_value = detected
                    auto_filled_labels.append(charger["id"].capitalize())
            schema_dict[vol.Optional(charger["id"])] = _energy_entity_picker(self.hass)
            if current_consumption_value:
                suggested_values[charger["id"]] = current_consumption_value

        return self.async_show_form(
            step_id="ev_charging_consumption",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema_dict), suggested_values
            ),
            description_placeholders={
                "auto_filled_note": _auto_filled_note(auto_filled_labels)
            },
        )

    def _charger_type_entity_id(self, charger: dict) -> str | None:
        """entity_id of this charger's "<id>_type" select entity -- a
        PwM EV PwM_EV_CONFIG_SELECTS entity in select.py, despite being
        keyed per-charger (see _CHARGER_TYPE_DESCRIPTIONS above)."""
        registry = er.async_get(self.hass)
        return registry.async_get_entity_id(
            "select", DOMAIN, f"{self.config_entry.entry_id}_{charger['id']}_type"
        )

    def _charger_type_current_value(self, charger: dict) -> str:
        """The charger's type, for pre-filling the field -- the
        description's own default when there is none (_charger_value())."""
        return (
            self._charger_value(charger, CHARGER_OPTION_TYPE)
            or _CHARGER_TYPE_DESCRIPTIONS[charger["id"]].default_option
        )

    def _charger_value(self, charger: dict, key: str) -> str | None:
        """Issue #203: one of the charger's picks -- this wizard run's, else
        the saved one."""
        collected = self._data.get(CONF_CHARGERS)
        if collected is not None:
            return collected.get(charger["id"], {}).get(key)
        return self._charger_saved_value(charger, key)

    def _charger_saved_value(self, charger: dict, key: str) -> str | None:
        """The pick in the options, else its entity's value (an
        installation from before #203 not yet migrated)."""
        stored = charger_option(self.config_entry, charger["id"], key)
        if stored is not None:
            return stored
        entity_id = (
            self._charger_type_entity_id(charger)
            if key == CHARGER_OPTION_TYPE
            else self._charger_text_entity_id(charger, key)
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        return state.state

    def _set_charger_value(self, charger: dict, key: str, value: str) -> None:
        """Issue #203: keep a pick for the options -- every charger's picks
        are copied in first, so the options get them all."""
        if CONF_CHARGERS not in self._data:
            self._data[CONF_CHARGERS] = {
                c["id"]: {
                    CHARGER_OPTION_TYPE: self._charger_type_current_value(c),
                    **{
                        k: self._charger_saved_value(c, k) or ""
                        for k in CHARGER_OPTION_KEYS
                        if k != CHARGER_OPTION_TYPE
                    },
                }
                for c in CHARGERS
            }
        self._data[CONF_CHARGERS].setdefault(charger["id"], {})[key] = value

    def _charger_text_entity_id(self, charger: dict, key: str) -> str | None:
        """entity_id of one of this charger's plain text.py fields --
        "charging_device_id" or "consumption_source_entity"
        (PwM_CHARGER_CONFIG_TEXTS in text.py) -- or None if the text
        platform hasn't registered it yet."""
        registry = er.async_get(self.hass)
        unique_id = f"{self.config_entry.entry_id}_{charger['id']}_{key}"
        return registry.async_get_entity_id("text", DOMAIN, unique_id)

    def _charger_text_current_value(self, charger: dict, key: str) -> str:
        """The charger's device or consumption source, for pre-filling the
        field -- "" when there is none (_charger_value())."""
        return self._charger_value(charger, key) or ""

    async def async_step_pool(self, user_input: Any | None = None):
        """Page 4: Pool abstraction layer (scaffolding for now)."""
        return await self._scaffold_step("pool", user_input)

    async def async_step_pv_surplus(self, user_input: Any | None = None):
        """Page 5: PV Surplus abstraction layer (scaffolding for now)."""
        return await self._scaffold_step("pv_surplus", user_input)

    async def _scaffold_step(self, step_id: str, user_input: Any | None):
        """A segment page that exists in the wizard but has no fields to
        configure yet. Shows an empty form (just a Submit button) so the
        page is in place -- fill in real fields here once that segment's
        abstraction layer is designed.
        """
        if user_input is not None:
            return await self._advance()
        return self.async_show_form(step_id=step_id, data_schema=vol.Schema({}))

    async def _advance(self):
        """Move to the next enabled segment's page, or finish the wizard."""
        while self._pending_segments:
            segment = self._pending_segments.pop(0)
            if segment == SEGMENT_EV_CHARGING:
                return await self.async_step_ev_charging()
            if segment == SEGMENT_POOL:
                return await self.async_step_pool()
            if segment == SEGMENT_PV_SURPLUS:
                return await self.async_step_pv_surplus()
        return self._finish()

    def _finish(self):
        """Write out the collected options and trigger a reload -- a moment
        later, so the options are stored and the dialog is closed first."""
        async_call_later(self.hass, 2, self._do_update)
        title = self.config_entry.data.get(CONF_NAME, self.config_entry.title)
        return self.async_create_entry(
            title=title,
            data=self._collected_options(),
            description=f"Power Management - {title}",
        )


class PwMngtConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """PwMngt's config flow.

    manifest.json's "single_config_entry" keeps Home Assistant from
    letting a second entry be added at all ("Add Entry" is disabled
    once one exists) -- the architecture assumes exactly one PwMngt
    instance (one Hub device, one PV Plant, etc.). Revisit this if a
    second instance ever makes sense -- e.g. a separate "simulator"
    instance for demos/debugging, which has been floated as an idea.
    """

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> PwMngtOptionsFlow:
        """Make the options flow (the "Configure" button) reachable."""
        return PwMngtOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: config_entries.ConfigEntry
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        """Issue #206: "Add car". Always offered -- Home Assistant asks
        only once -- and the dialog itself says when no charger is set up."""
        return {SUBENTRY_TYPE_CAR: PwMngtCarSubentryFlow}

    async def async_step_user(self, user_input=None):
        """Handle a config flow for PwMngt.

        Kept minimal on purpose -- just the name. Everything else is
        configured afterwards through Options ("Configure"), see
        PwMngtOptionsFlow above.
        """
        errors = {}

        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={"name": user_input[CONF_NAME]},
                options=user_input,
                description=f"Power Management - {user_input[CONF_NAME]}",
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=CONF_DEFAULT_NAME): str,
            }
        )

        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
