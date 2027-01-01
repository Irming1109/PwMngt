"""Read-only property accessors for the PwM PV device."""

from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from ..const import (
    BATTERY_FACTOR_MAX,
    BATTERY_FACTOR_MIN,
    CONF_ENTITY_MAP,
    DEFAULT_BATTERY_FACTOR,
    DEFAULT_BATTERY_MIN_SOC,
    DOMAIN,
    ENTITY_KEY_BATTERY_POWER,
    ENTITY_KEY_GRID_POWER,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_PV1_POWER,
    ENTITY_KEY_PV2_POWER,
    ENTITY_KEY_PV3_POWER,
    ENTITY_KEY_SELL_FORCE_OVERRIDE,
    GRID_CONNECTION_OFF_GRID,
    GRID_CONNECTION_STATUS_KEYS,
    GROWATT_MODBUS_HOUSE_CONSUMPTION,
    GROWATT_MODBUS_PLATFORM,
    GROWATT_VPP_CONTROL_STATE_KEY,
    POWER_SIGN_OPTIONS,
)
from ..helpers.entity_registry_helper import find_entity_by_name, find_entity_by_translation_key
from ..helpers.state_helper import read_float_state

_DEFAULT_HISTORY_PERIOD_DAYS = 7

_PV_POWER_KEYS = (ENTITY_KEY_PV1_POWER, ENTITY_KEY_PV2_POWER, ENTITY_KEY_PV3_POWER)

# Issue #233: the battery power's sign is checked from this many watts --
# below it the inverter's own use and the sensors' timing blur the balance.
_SIGN_CHECK_MIN_W = 1000.0
# The other sign must make PV + grid + battery match the house within this
# share of the battery power. The reported sign is then off by at least
# 1.5 times the battery power, which no real reading is.
_SIGN_CHECK_MAX_ERROR = 0.5
# "source" of PwM PV's House power when PwMngt calculates it itself
# (data/inverter_own_consumption.py).
HOUSE_SOURCE_CALCULATED = "calculated"


def power_sign(entry: ConfigEntry, entity_map_key: str) -> float:
    """-1.0 when the wizard's "invert sign" option for this power field is
    ticked (see POWER_SIGN_OPTIONS in const.py), else 1.0. Multiply the
    source entity's raw value by this, so Grid power is always positive =
    buying from the grid and Battery power positive = discharging,
    whatever the inverter itself reports. Fields without such an option
    are always 1.0."""
    option = POWER_SIGN_OPTIONS.get(entity_map_key)
    return -1.0 if option and entry.options.get(option) else 1.0


def battery_sign_is_wrong(
    battery_w: float, pv_w: float, grid_w: float, house_w: float
) -> bool:
    """Whether battery_w (normalized, positive = discharging) has the wrong
    sign: only the opposite one makes PV + grid + battery match the house.

    Issue #233 (Claus 2026-12-28): his growatt_modbus reported a steady
    10.4 kW charge as +10.4 and -10.4 kW in turns. Read as a discharge, the
    charge counted as the house's load, and the battery was turned down."""
    if abs(battery_w) < _SIGN_CHECK_MIN_W:
        return False
    error_with_other_sign = abs(pv_w + grid_w - battery_w - house_w)
    return error_with_other_sign < abs(battery_w) * _SIGN_CHECK_MAX_ERROR


def battery_power_sign(hass: HomeAssistant, entry: ConfigEntry, raw_w: float) -> float:
    """power_sign() for this raw Battery power reading, turned around when
    the energy balance shows that the source got the sign wrong. Needs the
    inverter's own house sensor: PwMngt's calculated house power is made
    from the battery power, so it can't check it."""
    sign = power_sign(entry, ENTITY_KEY_BATTERY_POWER)
    if abs(raw_w) < _SIGN_CHECK_MIN_W:
        return sign
    house_id = house_power_entity_id(hass, entry)
    house_state = hass.states.get(house_id) if house_id else None
    if house_state is None or house_state.attributes.get("source") in (None, HOUSE_SOURCE_CALCULATED):
        return sign
    entity_map = entry.options.get(CONF_ENTITY_MAP, {})

    def read(key: str) -> float | None:
        entity_id = entity_map.get(key)
        return read_float_state(hass.states.get(entity_id)) if entity_id else None

    house = read_float_state(house_state)
    grid = read(ENTITY_KEY_GRID_POWER)
    if house is None or grid is None:
        return sign
    pv = sum(read(key) or 0.0 for key in _PV_POWER_KEYS)
    grid *= power_sign(entry, ENTITY_KEY_GRID_POWER)
    return -sign if battery_sign_is_wrong(raw_w * sign, pv, grid, house) else sign


def battery_power_w(hass: HomeAssistant, entry: ConfigEntry) -> float | None:
    """Battery power (W, positive = discharging) straight from the source,
    with its sign checked -- every reader of the source goes through this.
    None when it isn't mapped or can't be read."""
    entity_id = entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_BATTERY_POWER)
    raw = read_float_state(hass.states.get(entity_id)) if entity_id else None
    return None if raw is None else raw * battery_power_sign(hass, entry, raw)


def _pv_entity_id(hass: HomeAssistant, entry: ConfigEntry, platform: str, key: str) -> str | None:
    """Entity id of one of the PwM PV device's own entities, looked up
    through the entity registry by unique_id ("<entry_id>_pv_<key>") --
    never by guessing the entity_id string, which changes with Home
    Assistant's "_2" de-duplication or a device rename. None if it isn't
    registered yet."""
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_pv_{key}"
    )


def battery_data_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/battery_data.py's battery_data sensor."""
    return _pv_entity_id(hass, entry, "sensor", "battery_data")


def inverter_own_consumption_today_entity_id(
    hass: HomeAssistant, entry: ConfigEntry
) -> str | None:
    """Entity id of the inverter's own consumption today (kWh, issue #77
    -- PwM_PV_DAILY_INTEGRAL_SENSORS in sensor.py)."""
    return _pv_entity_id(hass, entry, "sensor", "inverter_own_consumption_today")


def evening_reserve(hass: HomeAssistant, entry: ConfigEntry) -> float | None:
    """The SoC (%) that covers the house 17-21 (battery_data's
    evening_reserve, issue #73), or None while unknown."""
    entity_id = battery_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    value = state.attributes.get("evening_reserve") if state is not None else None
    return float(value) if isinstance(value, (int, float)) else None


def battery_soc_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of sensor.<pv>_battery_soc (sensor.py)."""
    return _pv_entity_id(hass, entry, "sensor", "battery_soc")


def battery_power_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of sensor.<pv>_battery_power (sensor.py, W, positive =
    discharging -- power_sign() applied)."""
    return _pv_entity_id(hass, entry, "sensor", "battery_power")


def grid_power_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of sensor.<pv>_grid_power (sensor.py, W, positive =
    buying -- power_sign() applied)."""
    return _pv_entity_id(hass, entry, "sensor", "grid_power")


def house_power_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of sensor.<pv>_house_power (data/inverter_own_consumption.py)."""
    return _pv_entity_id(hass, entry, "sensor", "house_power")


def solar_data_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/solar_data.py's solar_data sensor (its
    "pv_forecast_8_16_tomorrow" etc. attributes -- Old:
    sensor.solproduktion_imorgen_8_16)."""
    return _pv_entity_id(hass, entry, "sensor", "solar_data")


def pv_total_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of sensor.<pv>_pv_total (see PwM_PV_SUM_SENSORS in
    sensor.py) -- the live sum of PV1/PV2/PV3 power. Read by
    data/pv_shift_data.py."""
    return _pv_entity_id(hass, entry, "sensor", "pv_total")


def pv_big_shifts_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/solar_data.py's PV big shifts last 60 min sensor
    (data/pv_shift_data.py -- Old: sensor.udsving_60min)."""
    return _pv_entity_id(hass, entry, "sensor", "pv_big_shifts_last_60min")


def tenants_cover_on(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Issue #187: the "Cover tenants from battery" switch is on, Main
    meter power is picked and the inverter is a Growatt with the battery
    hold (data/battery_hold.py covers the tenants -- a Kostal can't), so
    a switch turned on anywhere else does nothing at all."""
    if not entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER):
        return False
    if find_entity_by_name(hass, GROWATT_MODBUS_PLATFORM, GROWATT_MODBUS_HOUSE_CONSUMPTION) is None:
        return False
    entity_id = _pv_entity_id(hass, entry, "switch", "tenants_cover")
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state == "on"


def tenants_power_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the "Tenants power" sensor (issue #187, sensor.py)."""
    return _pv_entity_id(hass, entry, "sensor", "tenants_power")


def tenants_energy_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the "Tenants energy" counter (issue #187, sensor.py) --
    None without Main meter power."""
    return _pv_entity_id(hass, entry, "sensor", "tenants_energy")


TENANTS_SOURCE_PROFILE = "profile"
TENANTS_SOURCE_PRELIMINARY = "preliminary"


def tenants_expected_kwh(
    hass: HomeAssistant, entry: ConfigEntry, tomorrow: bool = False
) -> tuple[list[float] | None, str | None]:
    """Issue #187: the tenants' expected kWh for each local hour 00-23 of
    today (or tomorrow), from data/tenants_profile.py, and where it comes
    from -- the weekday profile, else the preliminary day measured so far
    (TENANTS_SOURCE_*). (None, None) without Main meter power or while
    too little is measured for either."""
    entity_id = _pv_entity_id(hass, entry, "sensor", "tenants_consumption_profile")
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return None, None
    for key, source in (
        ("expected_tomorrow" if tomorrow else "expected_today", TENANTS_SOURCE_PROFILE),
        ("expected_preliminary", TENANTS_SOURCE_PRELIMINARY),
    ):
        hours = state.attributes.get(key)
        if isinstance(hours, list) and len(hours) == 24:
            return list(hours), source
    return None, None


def sell_override_on(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether the wizard's "Prioritize tenants" field (ENTITY_KEY_SELL_
    FORCE_OVERRIDE, the user's own boolean) reads "on". False when the
    field is empty or the entity has no state."""
    entity_id = entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_SELL_FORCE_OVERRIDE)
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state == "on"


def tenants_first(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Issue #197: the tenants get the sun before a car -- "Prioritize
    tenants" is on and Main meter power is picked."""
    return bool(entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER)) and sell_override_on(
        hass, entry
    )


def sun_sold_now(hass: HomeAssistant, entry: ConfigEntry, now: datetime) -> bool:
    """Issue #197: whether the battery's plan for today sells the sun
    straight to the grid this hour (battery_charge_status, #174)."""
    entity_id = battery_charge_status_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.attributes.get("today_direct_date") != now.date().isoformat():
        return False
    return now.hour in (state.attributes.get("today_direct_hours") or [])


def is_forced_charging(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether battery_data's "forced_charge" attribute (see
    data/battery_data.py) currently reads "on" -- i.e. the battery's
    minimum SoC is above its current SoC, so it's being charged from the
    grid on purpose.

    Until v0.3.21 this read a separate "Forced charge" scaffold sensor
    that nothing ever set; that sensor is gone and the value now lives on
    battery_data. Callers (data/balance_data.py) are unchanged.

    Fails safe to False when there's nothing real to read yet: the entity
    isn't registered, has no state, or hasn't computed anything yet. No
    caching -- an entity-registry lookup is just an in-memory dict lookup,
    cheap enough to redo on every call.
    """
    entity_id = battery_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.attributes.get("forced_charge") == "on"


def consumption_data_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/consumption_data.py's consumption_data sensor."""
    return _pv_entity_id(hass, entry, "sensor", "consumption_data")


def night_hour_consumption(hass: HomeAssistant, entry: ConfigEntry) -> dict[int, float]:
    """The house's expected use (kWh) in each hour 00-09, without the car
    chargers (issue #198: the hours a car may charge in). 00-05 an even
    share of the night (17-06) beyond 17-24, as the battery's charge plan
    counts it; an hour that isn't known is left out."""
    entity_id = consumption_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return {}

    def value(key: str) -> float | None:
        try:
            return float(state.attributes.get(key))
        except (TypeError, ValueError):
            return None

    expected: dict[int, float] = {}
    night = value("nighttime_average_adjusted")
    evening = value("evening_average_adjusted")
    late = value("late_evening_average_adjusted")
    if night is not None and evening is not None and late is not None:
        expected.update({hour: max(night - evening - late, 0.0) / 6 for hour in range(6)})
    hourly = state.attributes.get("day_hourly_average_adjusted")
    if isinstance(hourly, list):
        for hour, kwh in zip(range(6, 10), hourly):
            if isinstance(kwh, (int, float)):
                expected[hour] = float(kwh)
    return expected


def battery_size_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_size (see PwM_PV_CONFIG_SELECTS in
    select.py)."""
    return _pv_entity_id(hass, entry, "select", "battery_size")


def battery_nightly_target_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the PV device's Battery nightly target sensor (see
    PwM_BATTERY_NIGHTLY_TARGET_SENSORS in data/solar_data.py)."""
    return _pv_entity_id(hass, entry, "sensor", "battery_nightly_target")


def battery_target_end_time_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_target_end_time (see
    PwM_PV_CONFIG_SELECTS in select.py)."""
    return _pv_entity_id(hass, entry, "select", "battery_target_end_time")


def inverter_type(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """select.<pv>_inverter_type's option (e.g. "Kostal Plenticore"), or
    None while it has no state."""
    entity_id = _pv_entity_id(hass, entry, "select", "inverter_type")
    state = hass.states.get(entity_id) if entity_id else None
    return state.state if state is not None else None


def grid_connection_status_entity_id(hass: HomeAssistant) -> str | None:
    """Issue #128: the inverter integration's grid connection sensor (see
    GRID_CONNECTION_STATUS_KEYS), or None when none is installed."""
    for platform, translation_key in GRID_CONNECTION_STATUS_KEYS.items():
        entity_id = find_entity_by_translation_key(hass, platform, translation_key)
        if entity_id:
            return entity_id
    return None


def growatt_vpp_control_state_entity_id(hass: HomeAssistant) -> str | None:
    """Issue #135: growatt_modbus' "VPP Control State" sensor, or None
    when growatt_modbus doesn't have it."""
    return find_entity_by_translation_key(hass, GROWATT_MODBUS_PLATFORM, GROWATT_VPP_CONTROL_STATE_KEY)


def is_off_grid(hass: HomeAssistant) -> bool:
    """Issue #128: True while the inverter reports it is off the grid (a
    power cut). Only GRID_CONNECTION_OFF_GRID counts: anything else --
    no sensor, unknown/unavailable or the inverter's own "Unknown" while it
    resynchronises -- is not a power cut (see const.py)."""
    entity_id = grid_connection_status_entity_id(hass)
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state == GRID_CONNECTION_OFF_GRID


def battery_hold_power_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/battery_hold.py's "Battery hold power" sensor (W,
    Growatt only)."""
    return _pv_entity_id(hass, entry, "sensor", "battery_hold_power")


def inverter_control_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of switch.<pv>_inverter_control (switch.py, issue #124)."""
    return _pv_entity_id(hass, entry, "switch", "inverter_control")


def battery_command_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_command (see PwM_PV_CONFIG_SELECTS
    in select.py)."""
    return _pv_entity_id(hass, entry, "select", "battery_command")


def inverter_max_ac_kw_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_solar_inverter_max_ac_kw (see
    PwM_PV_CONFIG_SELECTS in select.py) -- the inverter's max AC output in
    kW. data/battery_hold.py takes 1 % of it as one Growatt-% (issue #54)."""
    return _pv_entity_id(hass, entry, "select", "solar_inverter_max_ac_kw")


def battery_mode_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_mode (see PwM_PV_CONFIG_SELECTS in
    select.py) -- Old: select.pv_battery_mode ("Auto"/"Manuel"). Not
    read by any Node-RED function node itself, but declared there for
    future use; Claus asked (2026-10-14) that PwMngt actually wire it
    up: while it's "manual", the whole charge/no-charge automation
    (data/battery_charge_decision.py and data/battery_charge_level.py)
    must not run at all."""
    return _pv_entity_id(hass, entry, "select", "battery_mode")


def is_battery_mode_manual(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """True while select.<pv>_battery_mode is "manual". Fails safe to
    False (i.e. automation runs) if the entity isn't registered or has
    no state yet -- same reasoning as is_forced_charging() above."""
    entity_id = battery_mode_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state == "manual"


def battery_charge_status_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the PV device's Battery charge status sensor (see
    PwM_PV_STATUS_SENSORS in sensor.py)."""
    return _pv_entity_id(hass, entry, "sensor", "battery_charge_status")


def battery_max_charge_effect_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_max_charge_effect (see
    PwM_PV_CONFIG_SELECTS in select.py)."""
    return _pv_entity_id(hass, entry, "select", "battery_max_charge_effect")


def battery_price_difference_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_pv_battery_price_difference (see
    PwM_PV_CONFIG_SELECTS in select.py)."""
    return _pv_entity_id(hass, entry, "select", "pv_battery_price_difference")


def energy_counter_entity_id(hass: HomeAssistant, entry: ConfigEntry, key: str) -> str | None:
    """Entity id of one of PwM PV's energy totals (kWh, PwM_PV_INTEGRAL_SENSORS
    in sensor.py), e.g. "energy_import"."""
    return _pv_entity_id(hass, entry, "sensor", key)


def battery_sell_price_difference_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_pv_battery_sell_price_difference -- issue
    #64's sale threshold (kr/kWh, 0 = off)."""
    return _pv_entity_id(hass, entry, "select", "pv_battery_sell_price_difference")


def battery_always_charge_price_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_pv_battery_always_charge_price -- issue
    #141's price for a full night charge (kr/kWh, 0 = off)."""
    return _pv_entity_id(hass, entry, "select", "pv_battery_always_charge_price")


def battery_min_soc_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<pv>_battery_min_soc (see PwM_PV_CONFIG_SELECTS
    in select.py)."""
    return _pv_entity_id(hass, entry, "select", "battery_min_soc")


def battery_min_soc(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """The SoC (%) the battery is discharged down to, as set in
    select.<pv>_battery_min_soc -- the "empty" level PwMngt's battery
    calculations count from (Node-RED: a fixed 5). Only used for
    calculations; the inverter's own discharge limit is set in the
    inverter. Falls back to DEFAULT_BATTERY_MIN_SOC while the select isn't
    registered or has no usable state yet."""
    entity_id = battery_min_soc_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    try:
        return float(state.state) if state is not None else DEFAULT_BATTERY_MIN_SOC
    except ValueError:
        return DEFAULT_BATTERY_MIN_SOC


def battery_factor(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """Issue #129: kWh of SoC per kWh the house takes from the battery --
    consumption_data's measured "battery_factor", or DEFAULT_BATTERY_FACTOR
    while it has none (or one outside BATTERY_FACTOR_MIN/MAX)."""
    return usable_factor(_consumption_data_attribute(hass, entry, "battery_factor"), DEFAULT_BATTERY_FACTOR)


def battery_sale_factor(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """Issue #186: kWh of SoC per kWh the battery sells to the grid --
    consumption_data's measured "battery_sale_factor", or battery_factor()
    while it has none (or one outside BATTERY_FACTOR_MIN/MAX). Only the
    sale uses it: battery_factor is a calibration measured on the house's
    consumption and doesn't fit energy sent to the grid."""
    return usable_factor(
        _consumption_data_attribute(hass, entry, "battery_sale_factor"),
        battery_factor(hass, entry),
    )


def charge_losses(hass: HomeAssistant, entry: ConfigEntry) -> dict | None:
    """Issue #222: consumption_data's measured "charge_losses" -- what a grid
    charge loses at each level (see data/charge_speed.py)."""
    value = _consumption_data_attribute(hass, entry, "charge_losses")
    return dict(value) if value else None


def usable_factor(value, default: float) -> float:
    """A measured battery factor, or default when it's missing or outside
    BATTERY_FACTOR_MIN/MAX (a measuring error)."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return value if BATTERY_FACTOR_MIN <= value <= BATTERY_FACTOR_MAX else default


def _consumption_data_attribute(hass: HomeAssistant, entry: ConfigEntry, key: str):
    entity_id = consumption_data_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    return state.attributes.get(key) if state is not None else None


def history_period_days_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.pwm_pv_history_period_days (see
    PwM_PV_CONFIG_SELECTS in select.py), or None if it isn't registered
    yet. Split out from history_period_days() below so a caller that
    needs to subscribe to this select's state changes (see
    data/consumption_data.py) doesn't have to repeat the
    entity-registry lookup itself.
    """
    unique_id = f"{entry.entry_id}_pv_history_period_days"
    return er.async_get(hass).async_get_entity_id("select", DOMAIN, unique_id)


def history_period_days(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """The number of days select.pwm_pv_history_period_days is currently
    set to (7/14/21/30) -- how far back a rolling consumption average
    (see data/consumption_data.py) should look.

    Falls back to _DEFAULT_HISTORY_PERIOD_DAYS in both cases where
    there's nothing real to read yet: the entity hasn't been registered
    at all, or its state isn't one of the expected numbers. No caching --
    same reasoning as is_forced_charging() above.
    """
    entity_id = history_period_days_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return _DEFAULT_HISTORY_PERIOD_DAYS
    try:
        return int(state.state)
    except ValueError:
        return _DEFAULT_HISTORY_PERIOD_DAYS
