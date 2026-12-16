"""Button entities for PwMngt.

The charger buttons below are scaffolding only: pressing one logs that it
was pressed, no action is actually sent anywhere yet. postpone_battery_charge
(the PV device's only button so far) is live -- see its own description.
"""

import logging

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .base import use_description_key_as_translation_key
from .data.battery_charge_decision import signal_postpone_battery_charge
from .devices import charger_device_info, installed_chargers, pv_device_info

LOGGER = logging.getLogger(__name__)

# Shown once, under the PV device.
PwM_PV_BUTTONS: list[ButtonEntityDescription] = [
    # Old key="pv_battery_udskyd" (button.pv_battery_udskyd), from Node-RED.
    # Old name="Udskyd ladning"
    # Toggles tonight's grid charge on/off: flips battery_charge_status
    # (data/battery_charge_decision.py) between "no_deferred" and
    # "not_calculated", same as Node-RED's own "Udskudt ?" toggle --
    # see that module's docstring for the exact rule and the midnight
    # reset.
    ButtonEntityDescription(
        key="postpone_battery_charge",
        name="Postpone battery charge until tomorrow",
        icon="mdi:pause-circle-outline",
    ),
]

# Issue #194: Node-RED's "lad nu / lad nat +5/+10/+50 km, fuld, nulstil"
# buttons are replaced by pwmngt.charge_car / pwmngt.reset_car_charge (the
# charger card's slider, #201). Old keys "ladeboks_1_tom_batteri_5/10/reset"
# ("Tøm batteri") did nothing in Node-RED -- built anew in issue #200.
PwM_CHARGER_BUTTONS: list[ButtonEntityDescription] = []


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up button entities for the PV device and each configured charger."""
    entities = []

    for description in PwM_PV_BUTTONS:
        entities.append(PwMngtPvButton(description, entry))

    for charger in installed_chargers(entry):
        for description in PwM_CHARGER_BUTTONS:
            entities.append(PwMngtButton(description, entry, charger))

    use_description_key_as_translation_key(entities)
    async_add_entities(entities)


class PwMngtPvButton(ButtonEntity):
    """A PV-device button entity (see PwM_PV_BUTTONS)."""

    _attr_has_entity_name = True

    def __init__(self, description: ButtonEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._entry = entry

    async def async_press(self) -> None:
        if self.entity_description.key == "postpone_battery_charge":
            async_dispatcher_send(
                self.hass, signal_postpone_battery_charge(self._entry.entry_id)
            )


class PwMngtButton(ButtonEntity):
    """A scaffolded PwMngt button entity. No live behaviour yet."""

    _attr_has_entity_name = True

    def __init__(
        self,
        description: ButtonEntityDescription,
        entry: ConfigEntry,
        charger: dict,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
        self._attr_device_info = charger_device_info(entry, charger)

    async def async_press(self) -> None:
        """Log the press. Functionality is not implemented yet."""
        LOGGER.info(
            "%s pressed (no functionality implemented yet)", self.entity_id
        )
