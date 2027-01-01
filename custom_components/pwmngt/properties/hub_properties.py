"""Read-only property accessors for the PwM hub device."""

from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from ..const import (
    CONF_ELECTRICITY_PRICE_SURCHARGE,
    CONF_ENTITY_MAP,
    DEPENDENCY_STROMLIGNING,
    DOMAIN,
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
)
from ..helpers.state_helper import read_float_state


def _hub_entity_id(hass: HomeAssistant, entry: ConfigEntry, platform: str, key: str) -> str | None:
    """Entity id of one of the PwM hub device's own entities, looked up
    through the entity registry by unique_id ("<entry_id>_<key>") -- same
    reasoning as pv_properties._pv_entity_id, just without the "_pv_"
    infix hub-level entities don't get (see select.py's PwMngtSelect)."""
    return er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )


def tariff_fuse_size_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<hub>_tariff_fuse_size (see PwM_CONFIG_SELECTS
    in select.py) -- the property's main fuse rating (A per phase)."""
    return _hub_entity_id(hass, entry, "select", "tariff_fuse_size")


def savings_data_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of data/savings_data.py's savings_data sensor."""
    return _hub_entity_id(hass, entry, "sensor", "savings_data")


def electricity_price_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the hub's "Electricity price (incl. VAT)" -- its
    statistics are the past hours' electricity_price()."""
    return _hub_entity_id(hass, entry, "sensor", "spot_electricity_price")


def sale_price_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of the hub's "Sale price" (excl. VAT)."""
    return _hub_entity_id(hass, entry, "sensor", "sale_price")


def billing_method_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<hub>_billing_method (see PwM_CONFIG_SELECTS in
    select.py) -- fixed-price vs. variable (spot) billing."""
    return _hub_entity_id(hass, entry, "select", "billing_method")


def billing_period_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<hub>_billing_period (see PwM_CONFIG_SELECTS in
    select.py) -- "Month" or "Quarter"."""
    return _hub_entity_id(hass, entry, "select", "billing_period")


def electricity_tax_entity_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """Entity id of select.<hub>_electricity_tax (see PwM_CONFIG_SELECTS in
    select.py) -- "Full" or "Reduced (electric heating)"."""
    return _hub_entity_id(hass, entry, "select", "electricity_tax")


# select.<hub>_billing_period's two option strings (select.py).
_BILLING_PERIOD_MONTH = "Month"
_BILLING_PERIOD_QUARTER = "Quarter"

# Denmark's electricity-tax threshold: 4000 kWh/year, i.e. 333.3 kWh per
# calendar month for a monthly-settled customer, or 1000 kWh per calendar
# quarter for a quarterly-settled one (Claus, 2026-10-16). Quarter is 3x
# the monthly figure, not a separately-defined number.
_TAX_THRESHOLD_KWH_MONTH = 4000 / 12  # 333.33...
_TAX_THRESHOLD_KWH_QUARTER = _TAX_THRESHOLD_KWH_MONTH * 3  # 1000.0

# select.<hub>_electricity_tax's option string meaning the reduced tier is
# in play at all for this household (select.py). Anything else ("Full")
# means every kWh is taxed at the full rate -- no threshold math.
_ELECTRICITY_TAX_REDUCED = "Reduced (electric heating)"


def billing_period_is_quarter(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether select.<hub>_billing_period is set to "Quarter" (vs. the
    default "Month") -- the flag savings_data.py's tax_period_id() uses to
    pick calendar months vs. calendar quarters as the electricity-tax
    reset period."""
    entity_id = billing_period_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.state == _BILLING_PERIOD_QUARTER


def billing_period_threshold_kwh(hass: HomeAssistant, entry: ConfigEntry) -> float:
    """The electricity-tax full-rate threshold (kWh) for the billing
    period selected in select.<hub>_billing_period -- 333.3 kWh/month or
    1000 kWh/quarter (Claus, 2026-10-16). Defaults to the monthly figure
    if the select is missing/unavailable (same as its own default_option
    in select.py)."""
    entity_id = billing_period_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    value = state.state if state is not None else None
    if value == _BILLING_PERIOD_QUARTER:
        return _TAX_THRESHOLD_KWH_QUARTER
    return _TAX_THRESHOLD_KWH_MONTH


def electricity_tax_reduced_enabled(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether this household ever gets the reduced electricity-tax rate
    above the threshold, per select.<hub>_electricity_tax -- False
    ("Full") means every kWh is taxed at the full rate, no threshold math
    at all (Claus, 2026-10-16). Defaults to False if the select is
    missing/unavailable, matching that select's own default_option
    ("Full") in select.py."""
    entity_id = electricity_tax_entity_id(hass, entry)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state in ("unknown", "unavailable"):
        return False
    return state.state == _ELECTRICITY_TAX_REDUCED


def electricity_price(hass: HomeAssistant, entry: ConfigEntry) -> float | None:
    """The electricity price (kr/kWh) to use everywhere PwMngt calculates
    money from the configured spot-price entity (Options -> Solar PV
    Plant -> Strømligning) -- that entity's current value, plus
    CONF_ELECTRICITY_PRICE_SURCHARGE added on top.

    Added (Claus, 2026-10-15): his own supplier charges a flat surcharge
    on top of what his configured Strømligning sensor reports, which that
    sensor has no way to know about itself. None of PwMngt's own code
    should read ENTITY_KEY_SPOT_ELECTRICITY_PRICE's entity directly any
    more -- always go through this instead, or the surcharge silently
    goes missing wherever it was skipped.

    Returns None (never a bare default) when the entity isn't configured
    or its state isn't a valid number -- same "don't invent a price"
    stance as every other input in this integration; it's each caller's
    own job to decide what, if anything, to fall back to.
    """
    entity_map = entry.options.get(CONF_ENTITY_MAP, {})
    entity_id = entity_map.get(ENTITY_KEY_SPOT_ELECTRICITY_PRICE) or None
    if entity_id is None:
        return None
    base_price = read_float_state(hass.states.get(entity_id))
    if base_price is None:
        return None
    surcharge = entry.options.get(CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0) or 0.0
    return base_price + surcharge


def electricity_prices_tomorrow(
    hass: HomeAssistant, entry: ConfigEntry, entity_id: str | None
) -> dict[int, float]:
    """Issue #71: tomorrow's real hourly prices (hour -> kr/kWh) from
    Strømligning's "tomorrow" binary_sensor (entity_id), plus the same
    surcharge as electricity_price(). Empty while the sensor is not "on" --
    before ~13:00 it carries Strømligning's own forecast (forecast_data),
    which no decision may be based on."""
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state != "on" or state.attributes.get("forecast_data"):
        return {}
    entries = state.attributes.get("prices")
    if not isinstance(entries, list):
        return {}
    surcharge = entry.options.get(CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0) or 0.0
    prices: dict[int, float] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            prices[int(str(item.get("start") or "")[11:13])] = float(item["price"]) + surcharge
        except (KeyError, TypeError, ValueError):
            continue
    return prices


# Issue #72: Strømligning's sale price for surplus production (spot price
# less the production tariffs) -- only exists when "Include sale prices for
# surplus production" is on in Strømligning's options. Always the
# VAT-exclusive one: a private seller gets no VAT on sold power (Claus,
# 2026-11-12), so production_price_vat is never used. That sensor is
# disabled by default in Strømligning and must be enabled; without it, the
# raw spot price without VAT is the sale price, as before #72.
_SALE_PRICE_TRANSLATION_KEYS = ("production_price_ex_vat",)
_SPOT_EX_VAT_TRANSLATION_KEY = "spotprice_ex_vat"
TOMORROW_SPOT_EX_VAT_TRANSLATION_KEY = "tomorrow_spotprice_ex_vat"


def _stromligning_state(hass: HomeAssistant, translation_key: str) -> State | None:
    """State of the single enabled Strømligning entity with this
    translation_key, or None (missing, disabled, more than one, or not
    loaded yet)."""
    registry = er.async_get(hass)
    matches = [
        entity.entity_id
        for entity in registry.entities.values()
        if entity.platform == DEPENDENCY_STROMLIGNING
        and entity.translation_key == translation_key
        and entity.disabled_by is None
    ]
    if len(matches) != 1:
        return None
    state = hass.states.get(matches[0])
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    return state


def _hourly_prices(state: State | None, day: str) -> dict[int, float]:
    """Hour -> kr/kWh from a Strømligning "prices" attribute, filtered to
    `day` ("YYYY-MM-DD", local). Quarter-hour entries (Strømligning's
    selectable resolution) are averaged into their hour."""
    entries = state.attributes.get("prices") if state is not None else None
    if not isinstance(entries, list):
        return {}
    sums: dict[int, list[float]] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        start = str(item.get("start") or "")
        if start[:10] != day:
            continue
        try:
            sums.setdefault(int(start[11:13]), []).append(float(item["price"]))
        except (KeyError, TypeError, ValueError):
            continue
    return {hour: sum(values) / len(values) for hour, values in sums.items()}


def sale_prices_today(hass: HomeAssistant, today: str) -> dict[int, float]:
    """Issue #72: today's sale price per hour (hour -> kr/kWh) -- what a
    sold kWh actually earns: Strømligning's sale price for surplus
    production when one of its sensors is on, else the spot price without
    VAT. Empty when neither is available."""
    for key in _SALE_PRICE_TRANSLATION_KEYS:
        prices = _hourly_prices(_stromligning_state(hass, key), today)
        if prices:
            return prices
    return _hourly_prices(_stromligning_state(hass, _SPOT_EX_VAT_TRANSLATION_KEY), today)


def sale_price_now(hass: HomeAssistant, now: datetime) -> tuple[float | None, str | None]:
    """Issue #86: the sale price (kr/kWh) for the hour `now` is in -- the
    same price sale_prices_today() gives that hour -- and the
    translation_key of the Strømligning sensor it came from. (None, None)
    when no price is available."""
    day = now.strftime("%Y-%m-%d")
    for key in (*_SALE_PRICE_TRANSLATION_KEYS, _SPOT_EX_VAT_TRANSLATION_KEY):
        prices = _hourly_prices(_stromligning_state(hass, key), day)
        if prices:
            return prices.get(now.hour), key
    return None, None


def sale_price_source_entity_ids(hass: HomeAssistant) -> list[str]:
    """Issue #86: the enabled Strømligning sensors sale_price_now() reads
    -- for state-change triggers."""
    keys = {*_SALE_PRICE_TRANSLATION_KEYS, _SPOT_EX_VAT_TRANSLATION_KEY}
    return [
        entity.entity_id
        for entity in er.async_get(hass).entities.values()
        if entity.platform == DEPENDENCY_STROMLIGNING
        and entity.translation_key in keys
        and entity.disabled_by is None
    ]


def sale_prices_tomorrow(hass: HomeAssistant, today: str, tomorrow: str) -> dict[int, float]:
    """Issue #72: tomorrow's sale price per hour (hour -> kr/kWh), or empty
    until Strømligning's real prices for tomorrow are out (its "tomorrow"
    binary_sensor is "on" and not forecast_data).

    Strømligning's sale-price sensors only carry today, so tomorrow is
    tomorrow's spot price without VAT less today's production-tariff
    deduction for the same hour (spot - sale price today) -- the tariffs
    don't change from day to day. Without a sale-price sensor the
    deduction is 0, i.e. the spot price as before #72."""
    state = _stromligning_state(hass, TOMORROW_SPOT_EX_VAT_TRANSLATION_KEY)
    if state is None or state.state != "on" or state.attributes.get("forecast_data"):
        return {}
    spot_tomorrow = _hourly_prices(state, tomorrow)
    if not spot_tomorrow:
        return {}
    spot_today = _hourly_prices(_stromligning_state(hass, _SPOT_EX_VAT_TRANSLATION_KEY), today)
    sale_today: dict[int, float] = {}
    for key in _SALE_PRICE_TRANSLATION_KEYS:
        sale_today = _hourly_prices(_stromligning_state(hass, key), today)
        if sale_today:
            break
    deductions = {
        hour: spot_today[hour] - sale_today[hour]
        for hour in sale_today
        if hour in spot_today
    }
    # An hour today doesn't have (DST) takes the average deduction.
    average = sum(deductions.values()) / len(deductions) if deductions else 0.0
    return {
        hour: price - deductions.get(hour, average)
        for hour, price in spot_tomorrow.items()
    }


def electricity_prices_today(
    hass: HomeAssistant, entry: ConfigEntry, today: str, surcharge: bool = True
) -> dict[int, float]:
    """Issue #61: today's hourly prices (hour -> kr/kWh) from the same
    entity as electricity_price() -- its "prices" attribute (Strømligning:
    [{"start", "price"}, ...]), filtered to today ("YYYY-MM-DD", local),
    plus the same surcharge (issue #75: surcharge=False leaves it out, to
    compare with Strømligning's own "tomorrow" prices). Empty when not
    available."""
    entity_map = entry.options.get(CONF_ENTITY_MAP, {})
    entity_id = entity_map.get(ENTITY_KEY_SPOT_ELECTRICITY_PRICE) or None
    state = hass.states.get(entity_id) if entity_id else None
    entries = state.attributes.get("prices") if state is not None else None
    if not isinstance(entries, list):
        return {}
    added = (entry.options.get(CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0) or 0.0) if surcharge else 0.0
    prices: dict[int, float] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        start = str(item.get("start") or "")
        if start[:10] != today:
            continue
        try:
            prices[int(start[11:13])] = float(item["price"]) + added
        except (KeyError, TypeError, ValueError):
            continue
    return prices
