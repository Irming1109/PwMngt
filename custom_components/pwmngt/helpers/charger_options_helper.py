"""Issue #203: the chargers' wizard picks kept in the config entry's options.

options[CONF_CHARGERS] = {"charger1": {"type": ..., "charging_device_id": ...,
"consumption_source_entity": ...}, ...} decides which chargers exist
(devices.installed_chargers()). The entities that show the picks --
select.<id>_type on PwM EV and the charger's two text entities -- read
them from here when they start and write a change made outside the wizard
back, so the two never drift apart.

Installations from before #203 have no CONF_CHARGERS until
async_migrate_charger_options() has read the entities' last values once.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import async_get as async_get_restore_state

from ..const import (
    CHARGER_OPTION_CONSUMPTION_SOURCE,
    CHARGER_OPTION_DEVICE,
    CHARGER_OPTION_TYPE,
    CHARGER_TYPE_NOT_INSTALLED,
    CONF_CHARGERS,
    CONF_SEGMENTS,
    DOMAIN,
    SEGMENT_EV_CHARGING,
)

LOGGER = logging.getLogger(__name__)

# Where each pick lives as an entity: (domain, unique_id suffix after
# "<entry>_<charger id>_"). The type select sits on PwM EV but is keyed per
# charger.
_OPTION_ENTITIES = {
    CHARGER_OPTION_TYPE: ("select", "type"),
    CHARGER_OPTION_DEVICE: ("text", CHARGER_OPTION_DEVICE),
    CHARGER_OPTION_CONSUMPTION_SOURCE: ("text", CHARGER_OPTION_CONSUMPTION_SOURCE),
}


def charger_options(entry: ConfigEntry) -> dict[str, dict[str, str]] | None:
    """All chargers' picks, or None before the migration."""
    stored = entry.options.get(CONF_CHARGERS)
    return stored if isinstance(stored, dict) else None


def charger_option(entry: ConfigEntry, charger_id: str, key: str) -> str | None:
    """One pick, or None when it isn't stored."""
    stored = charger_options(entry)
    if stored is None:
        return None
    value = stored.get(charger_id, {}).get(key)
    return value if isinstance(value, str) else None


@callback
def async_store_charger_option(
    hass: HomeAssistant, entry: ConfigEntry, charger_id: str, key: str, value: str
) -> None:
    """Write one pick back from its entity. Not before the migration: a
    single stored pick would make the other charger look not installed."""
    stored = charger_options(entry)
    if stored is None or charger_option(entry, charger_id, key) == value:
        return
    chargers = {cid: dict(values) for cid, values in stored.items()}
    chargers.setdefault(charger_id, {})[key] = value
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_CHARGERS: chargers})


@callback
def async_migrate_charger_options(hass: HomeAssistant, entry: ConfigEntry, charger_ids: list[str]) -> None:
    """Before #203 the picks lived only in the entities: copy their last
    values into the options once, before the platforms start. A charger
    whose type select was never registered is "Not installed"; one whose
    type can't be read leaves the options untouched (both chargers stay)
    until a later start can read it. Chargers used to exist without the EV
    Charging segment: one set up turns the segment on, so it stays."""
    if charger_options(entry) is not None:
        return
    registry = er.async_get(hass)
    restored = async_get_restore_state(hass).last_states

    def last_value(domain: str, unique_id: str) -> tuple[bool, str | None]:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        if entity_id is None:
            return False, None
        state = hass.states.get(entity_id)
        if state is None and entity_id in restored:
            state = restored[entity_id].state
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return True, None
        return True, state.state

    chargers: dict[str, dict[str, str]] = {}
    for charger_id in charger_ids:
        values: dict[str, str] = {}
        for key, (domain, suffix) in _OPTION_ENTITIES.items():
            registered, value = last_value(domain, f"{entry.entry_id}_{charger_id}_{suffix}")
            if key == CHARGER_OPTION_TYPE:
                if registered and value is None:
                    LOGGER.info("Charger %s's type can't be read yet - keeping all chargers", charger_id)
                    return
                value = value or CHARGER_TYPE_NOT_INSTALLED
            values[key] = value or ""
        chargers[charger_id] = values
    LOGGER.info("Chargers' wizard picks moved to the options: %s", chargers)
    options = {**entry.options, CONF_CHARGERS: chargers}
    segments = list(options.get(CONF_SEGMENTS, []))
    if SEGMENT_EV_CHARGING not in segments and any(
        values[CHARGER_OPTION_TYPE] != CHARGER_TYPE_NOT_INSTALLED for values in chargers.values()
    ):
        LOGGER.info("A charger is set up - turning the EV Charging segment on")
        options[CONF_SEGMENTS] = [*segments, SEGMENT_EV_CHARGING]
    hass.config_entries.async_update_entry(entry, options=options)
