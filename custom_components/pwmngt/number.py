"""Number entities for PwMngt chargers.

Scaffolding only: pressing/changing these stores the value locally and
nothing downstream reacts to it yet. Real behaviour comes in a later step.

min/max/step/unit below were read directly from the matching Node-RED
Companion number entities for Ladeboks 1 (via Developer Tools -> Template,
read-only).
"""

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import RestoreEntity

from .base import PwMngtNumberEntityDescription, use_description_key_as_translation_key
from .devices import charger_device_info, hub_device_info, installed_chargers

LOGGER = logging.getLogger(__name__)

# Shown once, under the main "PwM" hub device's "Configuration" tab --
PwM_CONFIG_NUMBERS: list[PwMngtNumberEntityDescription] = []

# Issue #192: Node-RED's "Ladeboks X antal faser" (phase count) is not a
# number any more -- the phases a car charges on are measured
# (data/charger_data.py, "Charging phases").
PwM_CHARGER_DIAGNOSTIC_NUMBERS: list[PwMngtNumberEntityDescription] = []

# Shown on the main entity list (day-to-day values).
# Issue #194: Node-RED's "lad nu" / "lad nat" km numbers are kept by the
# charger command now (data/charger_command.py), ordered through
# pwmngt.charge_car. Old key="ladeboks_1_lad_batteri" ("Tøm batteri") was
# never wired up -- issue #200. Old key="ladeboks_1_range" (the car's
# range) waits for a car integration (minimum range, #40).
PwM_CHARGER_NUMBERS: list[PwMngtNumberEntityDescription] = []


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up number entities for the hub and each configured charger."""
    entities = []

    for description in PwM_CONFIG_NUMBERS:
        entities.append(PwMngtNumber(description, entry))

    for charger in installed_chargers(entry):
        for description in PwM_CHARGER_DIAGNOSTIC_NUMBERS + PwM_CHARGER_NUMBERS:
            entities.append(PwMngtNumber(description, entry, charger))

    use_description_key_as_translation_key(entities)
    async_add_entities(entities)


class PwMngtNumber(NumberEntity, RestoreEntity):
    """A scaffolded PwMngt number entity. No live behaviour yet.

    Restores its last value on startup -- see PwMngtSelect's docstring in
    select.py for why this matters (a config entry reload would otherwise
    silently reset it to description.default_value).
    """

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(
        self,
        description: PwMngtNumberEntityDescription,
        entry: ConfigEntry,
        charger: dict | None = None,
    ) -> None:
        self.entity_description = description
        if charger is None:
            # Hub-level entity: belongs to the general "PwM" device.
            self._attr_unique_id = f"{entry.entry_id}_{description.key}"
            self._attr_device_info = hub_device_info(entry)
        else:
            self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
            self._attr_device_info = charger_device_info(entry, charger)
        self._attr_native_value = description.default_value

    async def async_added_to_hass(self) -> None:
        """Restore the last value -- see the class docstring."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        try:
            value = float(last_state.state)
        except ValueError:
            return
        description = self.entity_description
        if description.native_min_value <= value <= description.native_max_value:
            self._attr_native_value = value

    async def async_set_native_value(self, value: float) -> None:
        """Store the value locally. Functionality is not implemented yet."""
        LOGGER.info(
            "%s set to %s (no functionality implemented yet)", self.entity_id, value
        )
        self._attr_native_value = value
        self.async_write_ha_state()
