"""Switch entities for PwMngt.

- Inverter control (PwM PV, issue #124): lets PwMngt write battery_command
  and min_soc to the inverter itself -- see inverter/control.py. Off by
  default; until it is turned on, nothing is written to the inverter.
- Cover tenants from battery (PwM PV, issue #187): the battery also covers
  the tenants behind the main meter, and the night charge plans for them
  -- see data/battery_hold.py and data/battery_charge_decision.py. Off by
  default, and only created with Main meter power picked.
- Charger control (PwM EV, issue #192): one switch for every charger --
  will let PwMngt talk to the chargers itself (issue #199). Off by
  default; until then nothing reads it.
"""

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import RestoreEntity

from .base import use_description_key_as_translation_key
from .const import CONF_ENTITY_MAP, ENTITY_KEY_MAIN_METER_POWER
from .devices import ev_device_info, pv_device_info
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


# Issue #192 -- no Node-RED counterpart (#195 adds a selector in Node-RED
# itself). Like Inverter control, a control rather than a setting.
CHARGER_CONTROL_DESCRIPTION = SwitchEntityDescription(
    key="charger_control",
    name="Charger control",
    icon="mdi:ev-station",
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


class PwMngtChargerControlSwitch(PwMngtSettingSwitch):
    """Issue #192: shared by every charger, on PwM EV. Not shown on the
    charger card (#201) -- only under PwM EV."""

    def __init__(self, description: SwitchEntityDescription, entry: ConfigEntry) -> None:
        super().__init__(description, f"{entry.entry_id}_ev_{description.key}", ev_device_info(entry))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up the PV device's and PwM EV's switches."""
    entities = [
        PwMngtInverterControlSwitch(INVERTER_CONTROL_DESCRIPTION, entry),
        PwMngtChargerControlSwitch(CHARGER_CONTROL_DESCRIPTION, entry),
    ]
    if entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER):
        entities.append(PwMngtTenantsCoverSwitch(TENANTS_COVER_DESCRIPTION, entry))
    use_description_key_as_translation_key(entities)
    async_add_entities(entities)
