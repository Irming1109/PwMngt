"""Read-only accessors for the car chargers (PwM Charger1/2).

Each charger's consumption source (text.py's consumption_source_entity,
picked on the wizard's EV Charging page) -- data/consumption_data.py
takes it out of the house consumption (#23), and issue #33 uses the same
charger to keep the house battery from covering a car charge -- and the
charger's own entities by role (charger_entities(), issue #192), read by
data/charger_data.py.
"""

from __future__ import annotations

from dataclasses import dataclass

from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from ..const import (
    CHARGER_ENTITY_TRANSLATION_KEYS,
    CHARGER_POWER_TRANSLATION_KEYS,
    CHARGER_ROLE_OPERATOR,
    CHARGER_ROLE_STATUS,
    CHARGER_TYPE_INTEGRATION_DOMAINS,
    CHARGER_TYPE_NOT_INSTALLED,
    DOMAIN,
    EASEE_AUTHORIZATION_ATTRIBUTE,
    EASEE_OPERATOR_ENKEL,
    EASEE_OPERATOR_ID_ATTRIBUTE,
)
from ..devices import installed_chargers
from ..helpers.state_helper import read_float_state

# A charger drawing at least this much (W) is charging a car.
CAR_CHARGING_MIN_W = 1000.0
# Without a power sensor: a consumption source that changed within this
# long is charging. Easee's session energy moves in steps of ~1 kWh, i.e.
# every ~6 minutes at 11 kW, and less often at a lower current.
_ENERGY_FALLBACK_SECONDS = 10 * 60


@dataclass
class CarCharging:
    """Whether any charger is charging a car right now, and with how much
    (W) -- power_w is None when a charging charger has no power sensor
    (only its consumption source shows that it charges). power_unavailable:
    a charger's power sensor reads unavailable/unknown right now."""

    charging: bool
    power_w: float | None
    power_unavailable: bool = False


@dataclass
class ChargerEntities:
    """A charger's own entities by role (CHARGER_ENTITY_TRANSLATION_KEYS):
    entity_ids -- the enabled ones -- and disabled -- those the user has
    disabled (e.g. Easee's "current", issue #192)."""

    platform: str | None
    entity_ids: dict[str, str]
    disabled: dict[str, str]


def charger_type(hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> str | None:
    """The charger's "<id>_type" select option (Not installed / Wallbox /
    Easee / Other), or None before it has a state."""
    state = hass.states.get(_pwm_entity_id(hass, entry, "select", f"{charger_id}_type") or "")
    return state.state if state is not None else None


def charger_entities(hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> ChargerEntities:
    """The charger's own entities by role, found on its device -- the
    wizard's "Charging device" (charging_device_id), else the device of
    its consumption source -- on (platform, translation_key)."""
    platform = CHARGER_TYPE_INTEGRATION_DOMAINS.get(charger_type(hass, entry, charger_id) or "")
    keys = CHARGER_ENTITY_TRANSLATION_KEYS.get(platform or "")
    device_id = charger_device_id(hass, entry, charger_id)
    if keys is None or device_id is None:
        return ChargerEntities(platform, {}, {})
    registry = er.async_get(hass)
    by_key = {
        (entity.domain, entity.translation_key): entity
        for entity in er.async_entries_for_device(registry, device_id, include_disabled_entities=True)
        if entity.platform == platform
    }
    entity_ids: dict[str, str] = {}
    disabled: dict[str, str] = {}
    for role, domain_key in keys.items():
        entity = by_key.get(domain_key)
        if entity is None:
            continue
        if entity.disabled_by is None:
            entity_ids[role] = entity.entity_id
        else:
            disabled[role] = entity.entity_id
    return ChargerEntities(platform, entity_ids, disabled)


def charger_device_id(hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> str | None:
    """The device registry id of the charger itself: the wizard's
    "Charging device" text, else the device of its consumption source.
    Also what charger/easee.py writes to (issue #199)."""
    state = hass.states.get(_pwm_entity_id(hass, entry, "text", f"{charger_id}_charging_device_id") or "")
    if state is not None and state.state not in ("", "unknown", "unavailable"):
        return state.state
    for source_charger_id, source in consumption_sources(hass, entry):
        if source_charger_id == charger_id:
            source_entry = er.async_get(hass).async_get(source)
            return source_entry.device_id if source_entry is not None else None
    return None


def charger_control_on(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Issue #199: whether "Charger control" on PwM EV is on -- PwMngt
    writes the Charger commands to the chargers (charger/control.py)."""
    state = hass.states.get(_pwm_entity_id(hass, entry, "switch", "ev_charger_control") or "")
    return state is not None and state.state == "on"


def operator_controlled(hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> bool | None:
    """Issue #202: whether the charger's operator (Enkel Energi) runs it,
    so PwMngt must leave it alone -- None while that can't be read (the
    Easee integration is loading); keep the last answer then.

    Two signs, either is enough (Claus's history 2026-12-15..18):
    - The operator sensor says Enkel. It lags ~12 s after a switch, and
      after a switch in Easee's app it only follows once the integration
      is reloaded.
    - The charger requires authorization. Enkel turns that on, Easee off,
      and Home Assistant shows it at once, also after a switch in the app."""
    if charger_type(hass, entry, charger_id) in (None, STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    entities = charger_entities(hass, entry, charger_id)
    if entities.platform != "easee":
        return False
    operator = hass.states.get(entities.entity_ids.get(CHARGER_ROLE_OPERATOR, ""))
    status = hass.states.get(entities.entity_ids.get(CHARGER_ROLE_STATUS, ""))
    operator_id = operator.attributes.get(EASEE_OPERATOR_ID_ATTRIBUTE) if operator else None
    authorization = status.attributes.get(EASEE_AUTHORIZATION_ATTRIBUTE) if status else None
    if operator_id == EASEE_OPERATOR_ENKEL or authorization is True:
        return True
    if authorization is not False or (operator is not None and operator_id is None):
        return None
    return False


def _pwm_entity_id(hass: HomeAssistant, entry: ConfigEntry, domain: str, suffix: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{suffix}")


def consumption_source_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Each installed charger's consumption_source_entity (text.py),
    skipping a charger whose type is "Not installed" or whose field is
    empty. Looked up via the entity registry, never by entity_id
    string."""
    return [entity_id for _charger_id, entity_id in consumption_sources(hass, entry)]


def consumption_sources(hass: HomeAssistant, entry: ConfigEntry) -> list[tuple[str, str]]:
    """(charger id, consumption source entity_id) for each installed
    charger with the field filled in -- see consumption_source_entity_ids().
    The charger id names the field, e.g. for a Repair (config_check.py)."""
    registry = er.async_get(hass)
    sources: list[tuple[str, str]] = []
    for charger in installed_chargers(entry):
        prefix = f"{entry.entry_id}_{charger['id']}"
        type_entity_id = registry.async_get_entity_id("select", DOMAIN, f"{prefix}_type")
        type_state = hass.states.get(type_entity_id) if type_entity_id else None
        if type_state is not None and type_state.state == CHARGER_TYPE_NOT_INSTALLED:
            continue
        text_entity_id = registry.async_get_entity_id(
            "text", DOMAIN, f"{prefix}_consumption_source_entity"
        )
        text_state = hass.states.get(text_entity_id) if text_entity_id else None
        if text_state is None or text_state.state in ("", "unknown", "unavailable"):
            continue
        sources.append((charger["id"], text_state.state))
    return sources


def charger_power_entity_id(hass: HomeAssistant, source_entity_id: str) -> str | None:
    """The charging-power sensor on the same device as a charger's
    consumption source (CHARGER_POWER_TRANSLATION_KEYS), or None.

    Issue #89: a source from any other integration -- an energy meter on
    the supply of a charger PwMngt can't talk to (charger type "Other",
    e.g. a Shelly) -- uses the one sensor with device class power on that
    device. Without it, car_charging() would fall back to the energy
    counter moving, and a meter's standby draw moves it too."""
    registry = er.async_get(hass)
    source = registry.async_get(source_entity_id)
    if source is None or source.device_id is None:
        return None
    translation_key = CHARGER_POWER_TRANSLATION_KEYS.get(source.platform)
    entities = [
        entity
        for entity in er.async_entries_for_device(registry, source.device_id)
        if entity.domain == "sensor"
        and entity.platform == source.platform
        and entity.disabled_by is None
    ]
    if translation_key is not None:
        for entity in entities:
            if entity.translation_key == translation_key:
                return entity.entity_id
        return None
    power = [
        entity.entity_id
        for entity in entities
        if (entity.device_class or entity.original_device_class) == "power"
    ]
    return power[0] if len(power) == 1 else None


def car_charging_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """What car_charging() reads: each charger's power sensor, or its
    consumption source when it has none -- for state-change triggers."""
    return [
        charger_power_entity_id(hass, source) or source
        for source in consumption_source_entity_ids(hass, entry)
    ]


def _charger_setting_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Each charger's type select and consumption_source_entity text --
    the PwMngt entities consumption_source_entity_ids() reads."""
    registry = er.async_get(hass)
    entity_ids: list[str] = []
    for charger in installed_chargers(entry):
        prefix = f"{entry.entry_id}_{charger['id']}"
        for domain, suffix in (("select", "type"), ("text", "consumption_source_entity")):
            entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{prefix}_{suffix}")
            if entity_id:
                entity_ids.append(entity_id)
    return entity_ids


@callback
def async_track_car_charging(
    hass: HomeAssistant, entry: ConfigEntry, action: Callable[[Event | None], None]
) -> CALLBACK_TYPE:
    """Call action whenever a charger's power (or consumption source)
    changes -- for car_charging() triggers (issue #33).

    The chargers' settings are PwMngt's own select/text entities, and the
    text platform is set up after the sensor platform: when a sensor
    subscribes, their states may not exist yet, so the list of power
    sensors would come out empty and no trigger would ever fire. Hence
    the list is built again when those settings change and once Home
    Assistant has started. Returns the unsubscribe callback."""
    unsub_power: CALLBACK_TYPE | None = None

    @callback
    def _subscribe_power() -> None:
        nonlocal unsub_power
        if unsub_power is not None:
            unsub_power()
            unsub_power = None
        entity_ids = car_charging_entity_ids(hass, entry)
        if entity_ids:
            unsub_power = async_track_state_change_event(hass, entity_ids, action)

    @callback
    def _settings_changed(state_event: Event) -> None:
        _subscribe_power()
        action(state_event)

    @callback
    def _started(_hass: HomeAssistant) -> None:
        _subscribe_power()
        action(None)

    _subscribe_power()
    unsub_settings = async_track_state_change_event(
        hass, _charger_setting_entity_ids(hass, entry), _settings_changed
    )
    unsub_started = async_at_started(hass, _started)

    @callback
    def _unsubscribe() -> None:
        unsub_started()
        unsub_settings()
        if unsub_power is not None:
            unsub_power()

    return _unsubscribe


def car_charging(
    hass: HomeAssistant, entry: ConfigEntry, skip_charger: str | None = None
) -> CarCharging:
    """Whether any installed charger is charging a car right now (issue
    #33). A charger with a power sensor charges at CAR_CHARGING_MIN_W or
    more; one without counts as charging while its consumption source has
    changed within the last _ENERGY_FALLBACK_SECONDS (power unknown).
    skip_charger: leave this charger out (issue #200)."""
    charging = False
    power_known = True
    power_unavailable = False
    total_w = 0.0
    for charger_id, source in consumption_sources(hass, entry):
        if charger_id == skip_charger:
            continue
        power_entity_id = charger_power_entity_id(hass, source)
        if power_entity_id is not None:
            watts = _power_w(hass.states.get(power_entity_id))
            if watts is None:
                power_unavailable = True
            elif watts >= CAR_CHARGING_MIN_W:
                charging = True
                total_w += watts
            continue
        state = hass.states.get(source)
        value = read_float_state(state)
        if (
            value is not None
            and value > 0
            and (dt_util.utcnow() - state.last_changed).total_seconds() <= _ENERGY_FALLBACK_SECONDS
        ):
            charging = True
            power_known = False
    return CarCharging(charging, total_w if power_known else None, power_unavailable)


def _power_w(state) -> float | None:
    """A power sensor's value in W (Easee reports kW)."""
    value = read_float_state(state)
    if value is None:
        return None
    unit = state.attributes.get("unit_of_measurement")
    return value * 1000 if unit == "kW" else value
