"""Number entities for PwMngt.

Each car's km per kWh (PwMngtCarKmPerKwhNumber) is in use. The rest is
scaffolding only: pressing/changing these stores the value locally and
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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import RestoreEntity

from .base import PwMngtNumberEntityDescription, use_description_key_as_translation_key
from .const import CAR_KM_PER_KWH, DOMAIN
from .data.car_data import signal_cars
from .data.charger_command import signal_charger_setting
from .devices import car_device_info, charger_device_info, ev_installed, hub_device_info, installed_chargers
from .properties.car_properties import (
    KM_PER_KWH_MAX,
    KM_PER_KWH_MIN,
    Car,
    async_update_car,
    car_by_id,
    cars,
)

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

# Old key="ladeboks_1_effektivitet" (a select on the charger): on the car since
# issue #206. pwm-ev-card's km/kWh opens it.
CAR_KM_PER_KWH_NUMBER = PwMngtNumberEntityDescription(
    key=CAR_KM_PER_KWH,
    name="Km per kWh",
    icon="mdi:map-marker-distance",
    entity_category=EntityCategory.CONFIG,
    native_min_value=KM_PER_KWH_MIN,
    native_max_value=KM_PER_KWH_MAX,
    native_step=0.1,
    native_unit_of_measurement="km/kWh",
)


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

    if ev_installed(entry):
        for car in cars(entry):
            if car.efficiency_entity:
                # Issue #211: the car reports it, so it can't be set by hand.
                _remove_km_per_kwh(hass, entry, car)
                continue
            car_entities = [PwMngtCarKmPerKwhNumber(entry, car)]
            use_description_key_as_translation_key(car_entities)
            # With the car's subentry, so deleting the car takes it along.
            async_add_entities(car_entities, config_subentry_id=car.car_id)


def _km_per_kwh_unique_id(entry: ConfigEntry, car: Car) -> str:
    return f"{entry.entry_id}_{car.car_id}_{CAR_KM_PER_KWH}"


def _remove_km_per_kwh(hass: HomeAssistant, entry: ConfigEntry, car: Car) -> None:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("number", DOMAIN, _km_per_kwh_unique_id(entry, car))
    if entity_id is not None:
        registry.async_remove(entity_id)


class PwMngtCarKmPerKwhNumber(NumberEntity):
    """A car's km per kWh, kept in the car's config subentry like the rest
    of the car -- the same value as in the car's "Reconfigure" dialog."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, car: Car) -> None:
        self.entity_description = CAR_KM_PER_KWH_NUMBER
        self._attr_unique_id = _km_per_kwh_unique_id(entry, car)
        self._attr_device_info = car_device_info(entry, car.car_id, car.name)
        self._entry = entry
        self._car_id = car.car_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_cars(self._entry.entry_id), self.async_write_ha_state)
        )

    @property
    def native_value(self) -> float | None:
        car = car_by_id(self._entry, self._car_id)
        return car.km_per_kwh if car is not None else None

    async def async_set_native_value(self, value: float) -> None:
        LOGGER.info("%s set to %s", self.entity_id, value)
        async_update_car(self.hass, self._entry, self._car_id, {CAR_KM_PER_KWH: round(value, 1)})
        async_dispatcher_send(self.hass, signal_cars(self._entry.entry_id))
        async_dispatcher_send(self.hass, signal_charger_setting(self._entry.entry_id))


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
