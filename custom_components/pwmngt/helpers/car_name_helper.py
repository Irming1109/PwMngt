"""Issue #206: a car renamed on its device in Home Assistant takes that name.

The car's name is its subentry's title ("Change car"), shown by the charger's
"Car" and "Standard car" selects and the EV card. Renaming the device with
the pencil only sets the device's own name_by_user, so the car had two names
(Claus 2026-12-19). The device's name is moved to the car and cleared on the
device: kept there, it would overrule a later change in the dialog.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from ..devices import car_id_of_device
from ..properties.car_properties import car_by_id, car_name_error

LOGGER = logging.getLogger(__name__)


@callback
def async_take_car_names(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Take the names given to the cars' devices, also while PwMngt wasn't
    running. A changed name reloads the entry once its update listener runs."""
    registry = dr.async_get(hass)
    for device in list(dr.async_entries_for_config_entry(registry, entry.entry_id)):
        car = car_by_id(entry, car_id_of_device(device))
        if car is None or not device.name_by_user:
            continue
        name = device.name_by_user.strip()
        if car_name_error(entry, name, car.car_id) is not None:
            LOGGER.warning(
                "The car %s keeps its name: '%s' can't be used for a car or is taken by another",
                car.name, name,
            )
            continue
        if name != car.name:
            LOGGER.info("The car %s is renamed to %s, like its device", car.name, name)
            hass.config_entries.async_update_subentry(
                entry, entry.subentries[car.car_id], title=name
            )
        registry.async_update_device(device.id, name=name, name_by_user=None)


@callback
def async_follow_car_names(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Take a name as soon as a device is renamed; returns the unsubscribe."""

    @callback
    def _renamed(event: Event) -> None:
        if event.data["action"] == "update" and "name_by_user" in event.data["changes"]:
            async_take_car_names(hass, entry)

    return hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _renamed)
