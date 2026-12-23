"""Switch entities for PwMngt.

- Inverter control (PwM PV, issue #124): lets PwMngt write battery_command
  and min_soc to the inverter itself -- see inverter/control.py. Off by
  default; until it is turned on, nothing is written to the inverter.
- Cover tenants from battery (PwM PV, issue #187): the battery also covers
  the tenants behind the main meter, and the night charge plans for them
  -- see data/battery_hold.py and data/battery_charge_decision.py. Off by
  default, and only created with Main meter power picked.
- Skip daily charge tonight (on each car, issues #194/#217): no daily
  charge the coming night -- off again from 06.
  Node-RED's "efterfyld", which had no reset of its own.
- Charger control (PwM EV, issue #192): one switch for every charger --
  lets PwMngt write each charger's Charger command to the charger itself
  (issue #199) -- see charger/control.py. Off by default.
"""

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .base import use_description_key_as_translation_key
from .const import CAR_SKIP_NIGHT, CONF_ENTITY_MAP, ENTITY_KEY_MAIN_METER_POWER
from .data.car_data import signal_cars
from .data.charger_command import night_of, signal_charger_setting
from .devices import car_device_info, ev_installed, pv_device_info
from .properties.car_properties import Car, async_update_car, car_by_id, cars
from .charger.control import PwMngtChargerControlSwitch
from .inverter.control import PwMngtInverterControlSwitch

# New (issue #124) -- no Node-RED counterpart: in Node-RED the translator
# nodes were turned on and off by deploying/disabling them.
INVERTER_CONTROL_DESCRIPTION = SwitchEntityDescription(
    key="inverter_control",
    name="Inverter control",
    icon="mdi:solar-power-variant-outline",
    # No entity category: it is a control, not a setting, so it shows
    # under "Controls" on PwM PV (Rene's test, 2026-11-24).
)


# Issue #187 -- no Node-RED counterpart.
TENANTS_COVER_DESCRIPTION = SwitchEntityDescription(
    key="tenants_cover",
    name="Cover tenants from battery",
    icon="mdi:home-group",
)


# Issue #192/#199 -- no Node-RED counterpart: Node-RED checks the switch
# and sends nothing to the chargers while it is on. Like Inverter control,
# a control rather than a setting.
CHARGER_CONTROL_DESCRIPTION = SwitchEntityDescription(
    key="charger_control",
    name="Charger control",
    icon="mdi:ev-station",
)


# Issue #194 -- Node-RED's "Bil efterfyldes i nat / IKKE i nat"
# (select.ladeboks_X_efterfyld).
SKIP_DAILY_CHARGE_DESCRIPTION = SwitchEntityDescription(
    key="skip_daily_charge_tonight",
    name="Skip daily charge tonight",
    icon="mdi:sleep-off",
)


class PwMngtSettingSwitch(RestoreEntity, SwitchEntity):
    """A switch the user turns on and off, kept over a restart."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self, description: SwitchEntityDescription, unique_id: str, device_info
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = unique_id
        self._attr_device_info = device_info
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._attr_is_on = last_state.state == STATE_ON

    async def async_turn_on(self, **kwargs) -> None:
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self._attr_is_on = False
        self.async_write_ha_state()


class PwMngtTenantsCoverSwitch(PwMngtSettingSwitch):
    """Issue #187: a setting the user turns on -- PwMngt never turns it
    off itself; when the house's reserve is reached, the cover pauses
    (data/battery_hold.py) and starts again by itself. Read through
    pv_properties.tenants_cover_on()."""

    def __init__(self, description: SwitchEntityDescription, entry: ConfigEntry) -> None:
        super().__init__(description, f"{entry.entry_id}_pv_{description.key}", pv_device_info(entry))


class PwMngtSkipDailyChargeSwitch(SwitchEntity):
    """Issue #217: the car's, so it holds at whichever charger the car is
    plugged in to. It is kept as the night it is for, so it is off again
    from 06 by itself."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, car: Car) -> None:
        self.entity_description = SKIP_DAILY_CHARGE_DESCRIPTION
        self._attr_unique_id = f"{entry.entry_id}_{car.car_id}_{SKIP_DAILY_CHARGE_DESCRIPTION.key}"
        self._attr_device_info = car_device_info(entry, car.car_id, car.name)
        self._entry = entry
        self._car_id = car.car_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_cars(self._entry.entry_id), self.async_write_ha_state)
        )

    @property
    def is_on(self) -> bool:
        car = car_by_id(self._entry, self._car_id)
        return car is not None and car.skip_night == night_of(dt_util.now()).isoformat()

    async def async_turn_on(self, **kwargs) -> None:
        self._set(night_of(dt_util.now()).isoformat())

    async def async_turn_off(self, **kwargs) -> None:
        self._set(None)

    def _set(self, night: str | None) -> None:
        async_update_car(self.hass, self._entry, self._car_id, {CAR_SKIP_NIGHT: night})
        async_dispatcher_send(self.hass, signal_cars(self._entry.entry_id))
        async_dispatcher_send(self.hass, signal_charger_setting(self._entry.entry_id))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up the PV device's, PwM EV's and the cars' switches."""
    entities = [
        PwMngtInverterControlSwitch(INVERTER_CONTROL_DESCRIPTION, entry),
    ]
    if ev_installed(entry):
        entities.append(PwMngtChargerControlSwitch(CHARGER_CONTROL_DESCRIPTION, entry))
    if entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER):
        entities.append(PwMngtTenantsCoverSwitch(TENANTS_COVER_DESCRIPTION, entry))
    use_description_key_as_translation_key(entities)
    async_add_entities(entities)

    if ev_installed(entry):
        for car in cars(entry):
            car_entities = [PwMngtSkipDailyChargeSwitch(entry, car)]
            use_description_key_as_translation_key(car_entities)
            # With the car's subentry, so deleting the car takes it along.
            async_add_entities(car_entities, config_subentry_id=car.car_id)
