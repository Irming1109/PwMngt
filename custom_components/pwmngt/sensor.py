import logging
from datetime import datetime
from typing import Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    CONF_ENTITY_MAP,
    ENTITY_KEY_MAIN_FUSE_LOAD_L1,
    ENTITY_KEY_MAIN_FUSE_LOAD_L2,
    ENTITY_KEY_MAIN_FUSE_LOAD_L3,
    CONF_ELECTRICITY_PRICE_SURCHARGE,
    ENTITY_KEY_BATTERY_SOC,
    ENTITY_KEY_BATTERY_PV_CHARGED,
    ENTITY_KEY_BATTERY_PV_DISCHARGED,
    ENTITY_KEY_BATTERY_POWER,
    ENTITY_KEY_BATTERY_GRID_CHARGED_DAY,
    ENTITY_KEY_PV1_POWER,
    ENTITY_KEY_PV2_POWER,
    ENTITY_KEY_PV3_POWER,
    ENTITY_KEY_PV_DIRECT_CONSUMPTION,
    ENTITY_KEY_PV_TOTAL_CONSUMPTION,
    ENTITY_KEY_GRID_POWER,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_PV_FORECAST_TODAY,
    ENTITY_KEY_PV_FORECAST_TOMORROW,
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
)
from .devices import CHARGERS, charger_device_info, hub_device_info, pv_device_info
from .data.balance_data import PwM_BALANCE_DATA_SENSORS, PwMngtBalanceDataSensor
from .data.consumption_data import (
    PwM_CONSUMPTION_DATA_SENSORS,
    PwMngtConsumptionDataSensor,
    async_remove_legacy_consumption_entities,
)
from .data.solar_data import (
    PwM_BATTERY_NIGHTLY_TARGET_SENSORS,
    PwM_PV_BIG_SHIFTS_SENSORS,
    PwM_SOLAR_DATA_SENSORS,
    PwMngtBatteryNightlyTargetSensor,
    PwMngtPvBigShiftsSensor,
    PwMngtSolarDataCoordinator,
    PwMngtSolarDataSensor,
    async_remove_legacy_solar_entities,
)
from .data.battery_data import (
    PwM_BATTERY_DATA_SENSORS,
    PwMngtBatteryDataSensor,
    async_remove_legacy_battery_entities,
)
from .data.battery_charge_decision import (
    PwM_BATTERY_CHARGE_DECISION_SENSORS,
    PwMngtBatteryChargeDecisionSensor,
)
from .data.battery_charge_level import PwMngtBatteryChargeLevelController
from .data.battery_hold import (
    PwM_BATTERY_HOLD_SENSORS,
    PwMngtBatteryHoldSensor,
    battery_hold_supported,
)
from .data.battery_sell_decision import PwMngtBatterySellDecisionController
from .data.savings_data import (
    PwM_SAVINGS_DATA_SENSORS,
    PwM_SAVINGS_HEADLINE_SENSORS,
    PwM_SAVINGS_PERIOD_SENSORS,
    PwMngtSavingsDataSensor,
    PwMngtSavingsHeadlineSensor,
    PwMngtSavingsPeriodSensor,
)
from .data.grid_purchase_cost import grid_purchase_cost_entities
from .data.tenants_profile import PwMngtTenantsProfileSensor
from .data.inverter_derived_data import (
    PwMngtBatteryPvChargedDerivedSensor,
    PwMngtPvDirectConsumptionDerivedSensor,
    derivable_entity_map_keys,
)
from .data.inverter_own_consumption import (
    PwM_HOUSE_POWER_SENSORS,
    PwM_INVERTER_OWN_CONSUMPTION_SENSORS,
    PwMngtHousePowerSensor,
    PwMngtInverterOwnConsumptionSensor,
)
from .base import use_description_key_as_translation_key
from .helpers.last_period_helper import LastPeriodMixin
from .helpers.state_helper import read_float_state
from .properties import hub_properties, pv_properties

LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):   
    """Setup sensors."""
    sensors = []

    # consumption_data replaced consumption_snapshots_data,
    # consumption_averages_data and each charger's consumption_data
    # (v0.3.17) -- drop those from the entity registry.
    async_remove_legacy_consumption_entities(hass, entry)
    # battery_data's forced_charge attribute replaced the forced_charge
    # scaffold sensor (v0.3.21).
    async_remove_legacy_battery_entities(hass, entry)
    # solar_data's attributes replaced the pv_forecast_daytime_today/
    # _tomorrow scaffold sensors (v0.3.22).
    async_remove_legacy_solar_entities(hass, entry)

    for description in PwM_BALANCE_DATA_SENSORS:
        entity = PwMngtBalanceDataSensor(description, entry)
        LOGGER.info("Added balance-data sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # An empty field PwMngt can calculate itself on this install (Growatt
    # Modbus) gets the calculated sensor instead of the mirror -- same
    # unique_id, see data/inverter_derived_data.py.
    entity_map = entry.options.get(CONF_ENTITY_MAP, {})
    derived_keys = {
        key for key in derivable_entity_map_keys(hass) if not entity_map.get(key)
    }
    for description, entity_map_key in PwM_PV_MIRROR_SENSORS:
        if entity_map_key in derived_keys:
            entity = _derived_pv_sensor(hass, entry, description, entity_map_key)
            LOGGER.info("Added PV derived sensor with entity_id '%s'", entity.entity_id)
        else:
            entity = PwMngtPvMirrorSensor(
                description,
                entry,
                entity_map_key,
                zero_if_unconfigured=entity_map_key in _ZERO_IF_UNCONFIGURED_PV_POWER_KEYS,
            )
            LOGGER.info("Added PV mirror sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # Issue #99: the main fuse's phase loads, for the phase-load card --
    # only the phases picked in the wizard (optional fields).
    for description, entity_map_key in PwM_PV_PHASE_LOAD_SENSORS:
        if not entity_map.get(entity_map_key):
            continue
        entity = PwMngtPvMirrorSensor(description, entry, entity_map_key)
        LOGGER.info("Added PV phase load sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description, entity_map_keys in PwM_PV_SUM_SENSORS:
        entity = PwMngtPvSumSensor(description, entry, entity_map_keys)
        LOGGER.info("Added PV sum sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description, entity_map_key, split_fn in PwM_PV_SPLIT_SENSORS:
        entity = PwMngtGridSplitSensor(description, entry, entity_map_key, split_fn)
        LOGGER.info("Added PV split sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description, source_split_key in PwM_PV_INTEGRAL_SENSORS:
        entity = PwMngtEnergyIntegrationSensor(description, entry, source_split_key)
        LOGGER.info("Added PV energy-integration sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # Issue #152: the main meter's purchase -- only when that optional
    # field is picked, and read only by Grid purchase cost.
    if entity_map.get(ENTITY_KEY_MAIN_METER_POWER):
        description, entity_map_key, split_fn = PwM_PV_MAIN_METER_SPLIT_SENSOR
        sensors.append(PwMngtGridSplitSensor(description, entry, entity_map_key, split_fn))
        description, source_split_key = PwM_PV_MAIN_METER_INTEGRAL_SENSOR
        sensors.append(PwMngtEnergyIntegrationSensor(description, entry, source_split_key))
        # Issue #187: the tenants behind the main meter, outside the
        # inverter's own meter -- see PwMngtTenantsPowerSensor.
        sensors.append(PwMngtTenantsPowerSensor(PwM_PV_TENANTS_POWER_SENSOR, entry))
        description, source_split_key = PwM_PV_TENANTS_INTEGRAL_SENSOR
        sensors.append(PwMngtEnergyIntegrationSensor(description, entry, source_split_key))
        sensors.append(PwMngtTenantsProfileSensor(entry))

    # Issue #77: the inverter's own consumption (W) and today's kWh of it.
    # Issue #97: the house's power.
    for description in PwM_HOUSE_POWER_SENSORS:
        entity = PwMngtHousePowerSensor(description, entry)
        LOGGER.info("Added PV house power sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)
    for description in PwM_INVERTER_OWN_CONSUMPTION_SENSORS:
        entity = PwMngtInverterOwnConsumptionSensor(description, entry)
        LOGGER.info("Added PV inverter own consumption sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)
    for description, source_key in PwM_PV_DAILY_INTEGRAL_SENSORS:
        sensor_class = (
            PwMngtDailyEnergyLastPeriodSensor
            if description.key in _LAST_PERIOD_DAILY_KEYS
            else PwMngtDailyEnergyIntegrationSensor
        )
        entity = sensor_class(description, entry, source_key)
        LOGGER.info("Added PV daily energy-integration sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description, entity_map_key in PwM_HUB_MIRROR_SENSORS:
        entity = PwMngtHubMirrorSensor(description, entry, entity_map_key)
        LOGGER.info("Added hub mirror sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description in PwM_HUB_SALE_PRICE_SENSORS:
        entity = PwMngtSalePriceSensor(description, entry)
        LOGGER.info("Added hub sale price sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description in PwM_PV_SCAFFOLD_SENSORS:
        entity = PwMngtScaffoldSensor(description, entry)
        LOGGER.info("Added PV scaffold sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description in PwM_CONSUMPTION_DATA_SENSORS:
        entity = PwMngtConsumptionDataSensor(description, entry)
        LOGGER.info("Added PV consumption-data sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description, initial_option, initial_attributes in PwM_PV_STATUS_SENSORS:
        entity = PwMngtStatusSensor(description, entry, initial_option, initial_attributes)
        LOGGER.info("Added PV status sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    solar = PwMngtSolarDataCoordinator(hass, entry)
    for description in PwM_SOLAR_DATA_SENSORS:
        entity = PwMngtSolarDataSensor(solar, description, entry)
        LOGGER.info("Added PV solar-data sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)
    for description in PwM_BATTERY_NIGHTLY_TARGET_SENSORS:
        entity = PwMngtBatteryNightlyTargetSensor(solar, description, entry)
        LOGGER.info("Added PV battery nightly target sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)
    for description in PwM_PV_BIG_SHIFTS_SENSORS:
        entity = PwMngtPvBigShiftsSensor(solar, description, entry)
        LOGGER.info("Added PV big shifts sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)
    solar.async_start()
    entry.async_on_unload(solar.async_stop)

    for description in PwM_BATTERY_DATA_SENSORS:
        entity = PwMngtBatteryDataSensor(description, entry)
        LOGGER.info("Added PV battery-data sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description in PwM_BATTERY_CHARGE_DECISION_SENSORS:
        entity = PwMngtBatteryChargeDecisionSensor(description, entry)
        LOGGER.info("Added PV battery-charge-decision sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # Growatt only -- an inverter that holds its minimum SoC itself
    # doesn't need it. See data/battery_hold.py.
    if battery_hold_supported(hass):
        for description in PwM_BATTERY_HOLD_SENSORS:
            entity = PwMngtBatteryHoldSensor(description, entry, hass)
            LOGGER.info("Added PV battery-hold sensor with entity_id '%s'", entity.entity_id)
            sensors.append(entity)

    for description in PwM_SAVINGS_DATA_SENSORS:
        entity = PwMngtSavingsDataSensor(description, entry)
        LOGGER.info("Added savings-data sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    for description in PwM_SAVINGS_HEADLINE_SENSORS:
        entity = PwMngtSavingsHeadlineSensor(description, entry)
        LOGGER.info("Added savings headline sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # Issue #53: the period totals -- after savings_data, whose state they
    # read at startup (see PwMngtSavingsHeadlineSensor on why).
    for description in PwM_SAVINGS_PERIOD_SENSORS:
        entity = PwMngtSavingsPeriodSensor(description, entry)
        LOGGER.info("Added savings period sensor with entity_id '%s'", entity.entity_id)
        sensors.append(entity)

    # Issue #150: what the electricity bought has cost -- running total
    # plus today / this month / this year. See data/grid_purchase_cost.py.
    sensors.extend(grid_purchase_cost_entities(entry))

    # Not an entity -- only writes to battery_command (select.py) and
    # signals battery_charge_decision.py. See data/battery_charge_level.py.
    charge_level = PwMngtBatteryChargeLevelController(hass, entry)
    charge_level.async_start()
    entry.async_on_unload(charge_level.async_stop)

    # Not an entity -- only writes to battery_command (select.py). See
    # data/battery_sell_decision.py.
    sell_decision = PwMngtBatterySellDecisionController(hass, entry)
    sell_decision.async_start()
    entry.async_on_unload(sell_decision.async_stop)

    for charger in CHARGERS:
        for description in PwM_CHARGER_SENSORS:
            entity = PwMngtChargerSensor(description, entry, charger)
            LOGGER.info("Added charger sensor with entity_id '%s'", entity.entity_id)
            sensors.append(entity)

    use_description_key_as_translation_key(sensors)
    async_add_entities(sensors)


def _derived_pv_sensor(
    hass: HomeAssistant,
    entry: ConfigEntry,
    description: SensorEntityDescription,
    entity_map_key: str,
) -> SensorEntity:
    """The calculated sensor for one of data/inverter_derived_data.py's
    derivable fields."""
    if entity_map_key == ENTITY_KEY_BATTERY_PV_CHARGED:
        return PwMngtBatteryPvChargedDerivedSensor(description, entry, hass)
    if entity_map_key == ENTITY_KEY_PV_DIRECT_CONSUMPTION:
        return PwMngtPvDirectConsumptionDerivedSensor(description, entry, hass)
    # ENTITY_KEY_PV_TOTAL_CONSUMPTION: pv_direct_consumption integrated
    # into kWh, the same way Energy import/export integrate grid power.
    return PwMngtEnergyIntegrationSensor(description, entry, "pv_direct_consumption")


# ---------------------------------------------------------------------------
# Charger status sensors (read-only, scaffolding only). No value_fn / API
# backing yet -- each reports None until wired up.
# ---------------------------------------------------------------------------

PwM_CHARGER_SENSORS: list[SensorEntityDescription] = [
    # Old key="ladeboks_1_ampere" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 ampere" (Ladeboks 2 ... equivalent for Charger2)
    SensorEntityDescription(
        key="current",
        name="Current",
        icon="mdi:current-ac",
        native_unit_of_measurement="A",
    ),
    # Old key="ladeboks_1_effekt" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 effekt" (Ladeboks 2 ... equivalent for Charger2)
    SensorEntityDescription(
        key="power",
        name="Power",
        icon="mdi:flash",
        native_unit_of_measurement="W",
    ),
    # Old key="ladeboks_1_forbrug" / name="Ladeboks 1 forbrug" (the
    # current charging session's energy, from Node-RED) is deliberately
    # not ported: nothing in Kasper's or Claus's Node-RED, dashboards or
    # automations reads it (checked 2026-09-28). The chargers' 08-16
    # consumption the averages need now comes straight from Recorder --
    # see car_charger_consumption in data/consumption_data.py.
    # Old key="ladeboks_1_km" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 km" (Ladeboks 2 ... equivalent for Charger2)
    SensorEntityDescription(
        key="km_charged",
        name="Km charged",
        icon="mdi:map-marker-distance",
        native_unit_of_measurement="km",
    ),
    # Old key="ladeboks_1_mangler" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 mangler" (Ladeboks 2 ... equivalent for Charger2)
    SensorEntityDescription(
        key="remaining",
        name="Remaining",
        icon="mdi:progress-question",
    ),
    # Old key="ladeboks_1_faser_bestilt" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks_1_faser_bestilt" (Ladeboks 2 ... equivalent for Charger2)  # source was a Select entity in Node-RED; here it's an ENUM sensor
    SensorEntityDescription(
        key="ordered_phases",
        name="Ordered phases",
        icon="mdi:sine-wave",
        device_class=SensorDeviceClass.ENUM,
        options=["1", "3"],
    ),
    # Old key="ladeboks_1_tilstand" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 tilstand" (Ladeboks 2 ... equivalent for Charger2)  # source was a Select entity in Node-RED; here it's an ENUM sensor
    SensorEntityDescription(
        key="state",
        name="State",
        icon="mdi:information-outline",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "No car connected",
            "Inactive",
            "Paused",
            "Active - solar",
            "Active - manual",
            "No demand",
            "Unknown",
        ],
    ),
    # Old key="ladeboks_1_pv_ladning_aktiv" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 PV ladning aktiv" (Ladeboks 2 ... equivalent for Charger2)  # source was a Select entity in Node-RED; here it's an ENUM sensor
    SensorEntityDescription(
        key="surplus_charging_active",
        name="Surplus charging active",
        icon="mdi:solar-power",
        device_class=SensorDeviceClass.ENUM,
        options=["No", "Yes"],
    ),
]


class PwMngtChargerSensor(SensorEntity):
    """A scaffolded, read-only PwMngt charger sensor. No live value yet."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        charger: dict,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
        self._attr_device_info = charger_device_info(entry, charger)
        self._attr_native_value = None


# ---------------------------------------------------------------------------
# Hub-level "power balance" sensor -- moved to data/balance_data.py
# (PwM_BALANCE_DATA_SENSORS, PwMngtBalanceDataSensor, calculate_balance()),
# imported below.
# ---------------------------------------------------------------------------


# PV1/PV2/PV3 power: see PwMngtPvMirrorSensor's zero_if_unconfigured --
# these three default to 0 W instead of staying "unavailable" forever
# when the user hasn't picked a source entity (e.g. a plant with only
# two strings, never a PV3).
_ZERO_IF_UNCONFIGURED_PV_POWER_KEYS = frozenset(
    {ENTITY_KEY_PV1_POWER, ENTITY_KEY_PV2_POWER, ENTITY_KEY_PV3_POWER}
)

# ---------------------------------------------------------------------------
# PV-device sensors that live-mirror another entity's state. The source
# entity is picked by the user in Options -> Solar PV Plant and stored in
# entry.options[CONF_ENTITY_MAP] keyed by ENTITY_KEY_*. The second tuple
# element below is that lookup key, resolved to an entity_id in
# PwMngtPvMirrorSensor.__init__.
# ---------------------------------------------------------------------------

PwM_PV_MIRROR_SENSORS: list[tuple[SensorEntityDescription, str]] = [
    # Old key="batteri_soc" (sensor.batteri_soc)
    # NOTE: sensor.batteri_soc is itself just a read-only mirror of the
    # inverter's own battery SoC entity.
    (
        SensorEntityDescription(
            key="battery_soc",
            name="Battery SoC",
            icon="mdi:battery",
            device_class=SensorDeviceClass.BATTERY,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="%",
            # Issue #118: "97 %", not "97.0 %", everywhere in HA.
            suggested_display_precision=0,
        ),
        ENTITY_KEY_BATTERY_SOC,
    ),
    # Old key="batteri_ladet" (sensor.batteri_ladet), from Node-RED.
    (
        SensorEntityDescription(
            key="battery_pv_charged",
            name="Battery PV charged",
            icon="mdi:battery-arrow-up-outline",
            # Issue #79: a counter that only rises is ENERGY -- Home
            # Assistant rejects ENERGY_STORAGE with TOTAL_INCREASING.
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_BATTERY_PV_CHARGED,
    ),
    # Old key="batteri_afladet" (sensor.batteri_afladet), from Node-RED.
    (
        SensorEntityDescription(
            key="battery_pv_discharged",
            name="Battery discharged",
            icon="mdi:battery-arrow-down-outline",
            device_class=SensorDeviceClass.ENERGY,  # issue #79, as battery_pv_charged
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_BATTERY_PV_DISCHARGED,
    ),
    # Old key="batteri effekt" (sensor.batteri_effekt), from Node-RED.
    (
        SensorEntityDescription(
            key="battery_power",
            name="Battery power",
            icon="mdi:battery-sync-outline",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_BATTERY_POWER,
    ),
    # Old key="batteri_ladet_fra_grid_pr_dag" (sensor.batteri_ladet_fra_grid_pr_dag),
    # a daily utility_meter in Claus's HA. Resets at local midnight --
    # data/battery_data.py handles the reset.
    (
        SensorEntityDescription(
            key="battery_grid_charged_day",
            name="Battery grid charged (day)",
            icon="mdi:battery-charging-high",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_BATTERY_GRID_CHARGED_DAY,
    ),
    # Old key="PV1" (sensor.pv1), from Node-RED.
    (
        SensorEntityDescription(
            key="pv1_power",
            name="PV1 power",
            icon="mdi:solar-power",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_PV1_POWER,
    ),
    # Old key="PV2" (sensor.pv2), from Node-RED.
    (
        SensorEntityDescription(
            key="pv2_power",
            name="PV2 power",
            icon="mdi:solar-power",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_PV2_POWER,
    ),
    # Old key="PV3" (sensor.pv3), from Node-RED.
    (
        SensorEntityDescription(
            key="pv3_power",
            name="PV3 power",
            icon="mdi:solar-power",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_PV3_POWER,
    ),
    # Old key="pv forbrug direkte" (sensor.pv_forbrug_direkte), from Node-RED.
    (
        SensorEntityDescription(
            key="pv_direct_consumption",
            name="PV direct consumption",
            icon="mdi:home-import-outline",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_PV_DIRECT_CONSUMPTION,
    ),
    # Old key="pv_forbrug" (sensor.pv_forbrug), from Node-RED.
    (
        SensorEntityDescription(
            key="pv_total_consumption",
            name="PV total consumption",
            icon="mdi:counter",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_PV_TOTAL_CONSUMPTION,
    ),
    # Old key="Grid" (sensor.grid), from Node-RED.
    (
        SensorEntityDescription(
            key="grid_power",
            name="Grid power",
            icon="mdi:transmission-tower",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_GRID_POWER,
    ),
    # A single whole-plant forecast entity, not one per PV string -- most
    # installs only have one (e.g. from a Forecast.Solar-style integration).
    (
        SensorEntityDescription(
            key="pv_forecast_today",
            name="PV forecast today",
            icon="mdi:weather-sunny",
            # Issue #88: no device_class -- Home Assistant allows energy only
            # with total/total_increasing, and a forecast isn't a meter.
            # measurement keeps the statistics it already has.
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_PV_FORECAST_TODAY,
    ),
    (
        SensorEntityDescription(
            key="pv_forecast_tomorrow",
            name="PV forecast tomorrow",
            icon="mdi:weather-sunny",
            # Issue #88: no device_class -- Home Assistant allows energy only
            # with total/total_increasing, and a forecast isn't a meter.
            # measurement keeps the statistics it already has.
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="kWh",
        ),
        ENTITY_KEY_PV_FORECAST_TOMORROW,
    ),
]


# ---------------------------------------------------------------------------
# PV-device sensors for values PwMngt computes internally itself, rather
# than mirror an external entity -- same scaffold-now-compute-later
# pattern as the other scaffold sensors in this file. Each
# stays at native_value=None ("unknown") until that calculation lands.
# ---------------------------------------------------------------------------

PwM_PV_SCAFFOLD_SENSORS: list[SensorEntityDescription] = [
    # battery_nightly_target, pv_forecast_daytime_today and
    # pv_forecast_daytime_tomorrow used to be scaffold sensors here. All
    # three are now calculated by data/solar_data.py (v0.3.22):
    # battery_nightly_target stays a sensor (same unique_id, so its
    # entity_id is unchanged); the two forecasts are now solar_data
    # replaced by solar_data (Claus switched both 11-16 windows to 08-16;
    # see data/solar_data.py) and the old entities are removed by
    # async_remove_legacy_solar_entities().
    # "forced_charge" (old: input_boolean.tvangslad_batteri) used to be a
    # scaffold sensor here. It's now the "forced_charge" attribute of
    # data/battery_data.py's battery_data sensor (v0.3.21), read through
    # pv_properties.is_forced_charging(); the old entity is removed from
    # the registry by async_remove_legacy_battery_entities().
]


# ---------------------------------------------------------------------------
# PV-device ENUM status sensors that a not-yet-ported Node-RED flow will
# set. Unlike PwM_PV_SCAFFOLD_SENSORS they start at a real "nothing
# decided yet" option instead of None ("Unknown"). Options are translation
# keys; the display text (English/Danish) lives in strings.json /
# translations/*.json under entity.sensor.<key>.state.
# ---------------------------------------------------------------------------

PwM_PV_STATUS_SENSORS: list[tuple[SensorEntityDescription, str, dict]] = [
    # "battery_charge_status" (sensor.pv_battery_charge in Node-RED) used
    # to be a scaffold here. It's now computed by
    # data/battery_charge_decision.py (Node-RED's "Skal batteri lades"),
    # v0.3.24.
]


class PwMngtStatusSensor(SensorEntity):
    """A PV-device ENUM status sensor (see PwM_PV_STATUS_SENSORS). Holds
    its initial option and attributes until the flow that sets it is
    ported."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        initial_option: str,
        initial_attributes: dict,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = initial_option
        self._attr_extra_state_attributes = dict(initial_attributes)


class PwMngtScaffoldSensor(SensorEntity):
    """A PV-device sensor for a value PwMngt computes internally itself
    (see PwM_PV_SCAFFOLD_SENSORS). Stays at native_value=None until
    then.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None


# Issue #99 (Claus 2026-11-17): the main fuse's three phase loads (A), as
# picked in the wizard, so the phase-load card (www/pwm-cards.js) can find
# them on the PV device like the other PwM cards find theirs.
PwM_PV_PHASE_LOAD_SENSORS: list[tuple[SensorEntityDescription, str]] = [
    (
        SensorEntityDescription(
            key=f"main_fuse_load_{phase}",
            name=f"Main fuse load {phase.upper()}",
            icon="mdi:current-ac",
            device_class=SensorDeviceClass.CURRENT,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="A",
            suggested_display_precision=1,
        ),
        entity_map_key,
    )
    for phase, entity_map_key in (
        ("l1", ENTITY_KEY_MAIN_FUSE_LOAD_L1),
        ("l2", ENTITY_KEY_MAIN_FUSE_LOAD_L2),
        ("l3", ENTITY_KEY_MAIN_FUSE_LOAD_L3),
    )
]


# ---------------------------------------------------------------------------
# PV-device sensors computed as the live sum of several other configured
# entities' states, rather than a 1:1 mirror of a single one. Each tuple's
# second element is the ordered set of ENTITY_KEY_* to add together.
# ---------------------------------------------------------------------------

PwM_PV_SUM_SENSORS: list[tuple[SensorEntityDescription, tuple[str, ...]]] = [
    (
        SensorEntityDescription(
            key="pv_total",
            name="PV total",
            icon="mdi:solar-power-variant",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        (ENTITY_KEY_PV1_POWER, ENTITY_KEY_PV2_POWER, ENTITY_KEY_PV3_POWER),
    ),
]


# ---------------------------------------------------------------------------
# PV-device sensors computed as a live, sign-based split of a single other
# configured entity's state -- e.g. "Grid" power split into an import-only
# and an export-only power sensor. Each tuple is (description,
# entity_map_key of the single source, split_fn(value) -> value).
#
# PwM_PV_INTEGRAL_SENSORS below integrates these two over time into kWh
# totals (Energy import / Energy export).
# ---------------------------------------------------------------------------

PwM_PV_SPLIT_SENSORS: list[tuple[SensorEntityDescription, str, Callable[[float], float]]] = [
    # Old key="grid_kob" (sensor.grid_kob), Jinja template (positive split of "Grid").
    (
        SensorEntityDescription(
            key="grid_import_power",
            name="Grid import power",
            icon="mdi:transmission-tower-import",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_GRID_POWER,
        lambda value: value if value > 0 else 0.0,
    ),
    # Old key="grid_salg" (sensor.grid_salg), Jinja template (negative split of "Grid").
    (
        SensorEntityDescription(
            key="grid_export_power",
            name="Grid export power",
            icon="mdi:transmission-tower-export",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_GRID_POWER,
        lambda value: -value if value < 0 else 0.0,
    ),
    # Issue #87 (Claus 2026-11-16) -- no Node-RED counterpart: Battery
    # power split into charging and discharging (normalized, positive =
    # discharge), for the battery energy totals below.
    (
        SensorEntityDescription(
            key="battery_charge_power",
            name="Battery charge power",
            icon="mdi:battery-arrow-up",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_BATTERY_POWER,
        lambda value: -value if value < 0 else 0.0,
    ),
    (
        SensorEntityDescription(
            key="battery_discharge_power",
            name="Battery discharge power",
            icon="mdi:battery-arrow-down",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="W",
        ),
        ENTITY_KEY_BATTERY_POWER,
        lambda value: value if value > 0 else 0.0,
    ),
]


# ---------------------------------------------------------------------------
# PV-device sensors that integrate one of the split power (W) sensors above
# (or PV total, issue #85) over time into a cumulative energy (kWh) total -- a left-Riemann-sum
# approximation, same method as Home Assistant's built-in "Integration -
# Riemann sum" helper (`platform: integration`, method: left, unit_prefix:
# k; only the state is rounded). Each tuple is (description, source_split_key).
#
# source_split_key is the description key of the PwMngt split sensor in
# PwM_PV_SPLIT_SENSORS (or sum sensor in PwM_PV_SUM_SENSORS) above -- not
# something the user maps. It's resolved
# to an entity_id through the entity registry (unique_id
# "<entry_id>_pv_<key>"), never by guessing the entity_id string: that
# depends on the device name and on Home Assistant's "_2" de-duplication
# (Kasper's own install has sensor.pwm_pv_grid_import_power_2). A
# hardcoded "sensor.grid_import_power" used here before never matched
# any install, so both totals sat at 0.0 (found 2026-09-28).
# ---------------------------------------------------------------------------

PwM_PV_INTEGRAL_SENSORS: list[tuple[SensorEntityDescription, str]] = [
    # Old key="integration_grid_samlet_kob". Integrates grid_import_power.
    (
        SensorEntityDescription(
            key="energy_import",
            name="Energy import",
            icon="mdi:import",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "grid_import_power",
    ),
    # Old key="integration_grid_samlet_salg". Integrates grid_export_power.
    (
        SensorEntityDescription(
            key="energy_export",
            name="Energy export",
            icon="mdi:export",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "grid_export_power",
    ),
    # Issue #85 (Claus 2026-11-16) -- no Node-RED counterpart: the PV
    # production in kWh, for Home Assistant's Energy dashboard. Integrates
    # PV total (PwM_PV_SUM_SENSORS, PV1 + PV2 + PV3) -- the same for every
    # inverter, and free of the jumps Growatt's own energy totals have.
    (
        SensorEntityDescription(
            key="pv_production",
            name="PV production",
            icon="mdi:solar-power-variant",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "pv_total",
    ),
    # Issue #87 (Claus 2026-11-16) -- no Node-RED counterpart: the energy
    # into and out of the battery, grid charging included (Battery PV
    # charged counts PV only), for the Energy dashboard's battery system.
    (
        SensorEntityDescription(
            key="battery_energy_charged",
            name="Battery energy charged",
            icon="mdi:battery-arrow-up-outline",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "battery_charge_power",
    ),
    (
        SensorEntityDescription(
            key="battery_energy_discharged",
            name="Battery energy discharged",
            icon="mdi:battery-arrow-down-outline",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "battery_discharge_power",
    ),
]


# Issue #152 -- no Node-RED counterpart: the purchase measured at the
# property's main board (optional field Main meter power), split and
# integrated exactly like Grid import power / Energy import. Only created
# when the field is picked; only data/grid_purchase_cost.py reads it.
PwM_PV_MAIN_METER_SPLIT_SENSOR: tuple[SensorEntityDescription, str, Callable[[float], float]] = (
    SensorEntityDescription(
        key="main_meter_import_power",
        name="Main meter import power",
        icon="mdi:transmission-tower-import",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="W",
    ),
    ENTITY_KEY_MAIN_METER_POWER,
    lambda value: value if value > 0 else 0.0,
)
PwM_PV_MAIN_METER_INTEGRAL_SENSOR: tuple[SensorEntityDescription, str] = (
    SensorEntityDescription(
        key="main_meter_energy_import",
        name="Main meter energy import",
        icon="mdi:import",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    "main_meter_import_power",
)


# Issue #187 -- no Node-RED counterpart: what the tenants behind the main
# meter use, i.e. the main meter minus the inverter's own grid meter (both
# positive = buying). Only created with Main meter power picked. Signed on
# purpose: the two meters update at different moments, so the difference
# dips below 0 now and then -- clamping those dips away would count every
# one of them up and overstate the tenants. The energy counter is
# therefore state_class TOTAL (it may fall a little), and
# data/tenants_profile.py clamps each whole hour at 0 instead.
PwM_PV_TENANTS_POWER_SENSOR = SensorEntityDescription(
    key="tenants_power",
    name="Tenants power",
    icon="mdi:home-group",
    device_class=SensorDeviceClass.POWER,
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement="W",
)
PwM_PV_TENANTS_INTEGRAL_SENSOR: tuple[SensorEntityDescription, str] = (
    SensorEntityDescription(
        key="tenants_energy",
        name="Tenants energy",
        icon="mdi:home-group",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    "tenants_power",
)


# Issue #151: the daily totals with a last_period attribute (yesterday's
# total). Not PV production today -- Claus 2026-12-01: that one is on the
# Energy dashboard.
_LAST_PERIOD_DAILY_KEYS = {"inverter_own_consumption_today"}


# Issue #77: like PwM_PV_INTEGRAL_SENSORS, but back to 0 at local
# midnight (PwMngtDailyEnergyIntegrationSensor). The source key is a PwM PV
# sensor's description key.
PwM_PV_DAILY_INTEGRAL_SENSORS: list[tuple[SensorEntityDescription, str]] = [
    (
        SensorEntityDescription(
            key="inverter_own_consumption_today",
            name="Inverter own consumption today",
            icon="mdi:flash-triangle-outline",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        "inverter_own_consumption",
    ),
    # Issue #108 (Claus 2026-11-20) -- no Node-RED counterpart: today's
    # PV production, the daily view of PV production (#85). Integrates the
    # same PV total, so it matches that sensor's rise over the day.
    (
        SensorEntityDescription(
            key="pv_production_today",
            name="PV production today",
            icon="mdi:solar-power-variant",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement="kWh",
            suggested_display_precision=2,
        ),
        "pv_total",
    ),
]


# ---------------------------------------------------------------------------
# Hub-device sensors that live-mirror another entity's state, picked by
# the user in Options -> Solar PV Plant. Same tuple shape and wiring as
# PwM_PV_MIRROR_SENSORS: second element is the ENTITY_KEY_* entity_map
# lookup key, resolved to an entity_id in PwMngtHubMirrorSensor.__init__.
# ---------------------------------------------------------------------------

# Issue #86 (Claus 2026-11-16) -- no Node-RED counterpart: the price a sold
# kWh earns right now, for Home Assistant's Energy dashboard (export
# price). The same price the sale plan and the savings book sales at
# (hub_properties.sale_price_now()): Strømligning's sale price for surplus
# production, else the spot price without VAT.
PwM_HUB_SALE_PRICE_SENSORS: list[SensorEntityDescription] = [
    SensorEntityDescription(
        key="sale_price",
        name="Sale price",
        icon="mdi:cash-plus",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="kr/kWh",
    ),
]

PwM_HUB_MIRROR_SENSORS: list[tuple[SensorEntityDescription, str]] = [
    # Old key="el_kobspris_variabel"
    # Computed natively by the Stromligning integration. Renamed from
    # "Spot electricity price" (Claus, 2026-10-15): it mirrors the
    # VAT/tariff-inclusive total price, not the raw spot price -- the old
    # name was misleading both here and in the setup wizard. Key/entity_id
    # (spot_electricity_price) deliberately left unchanged -- only the
    # display name, to avoid breaking existing installs' stored entity_map.
    (
        SensorEntityDescription(
            key="spot_electricity_price",
            name="Electricity price (incl. VAT)",
            icon="mdi:cash",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement="kr/kWh",
        ),
        ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
    ),
]


# ---------------------------------------------------------------------------
# PV-device "consumption data" sensor -- lives in data/consumption_data.py
# (PwM_CONSUMPTION_DATA_SENSORS, PwMngtConsumptionDataSensor), imported above.
# ---------------------------------------------------------------------------


# Attribute names Home Assistant itself derives from an entity's own
# properties (icon, unit_of_measurement, device_class, etc. -- set via
# each mirror's own SensorEntityDescription) rather than from
# extra_state_attributes. They still show up in a source entity's
# state.attributes dict, so they have to be filtered back out when
# copying "everything else" from the source -- otherwise the source's
# friendly_name/icon/unit would leak in and clash with the mirror's own.
_MIRROR_SKIP_ATTRIBUTES = {
    "assumed_state",
    "attribution",
    "device_class",
    "entity_picture",
    "friendly_name",
    "icon",
    "state_class",
    "supported_features",
    "unit_of_measurement",
}


# Issue #131: for this long after the source comes back from
# unknown/unavailable, a counter mirror doesn't take a drop that looks like
# the source's restart rather than a reading (see _is_restart_glitch()).
# Rene's Kostal reported 0.0 for a minute after each restart, and for up
# to 15 minutes while it was switched off for a battery replacement.
_RESTART_GLITCH_SECONDS = 1800
# The same line as Home Assistant's meter reset: a drop of more than 10 %.
_RESTART_DROP_FACTOR = 0.9


class _PwMngtMirrorSensor(SensorEntity):
    """Shared base for PwMngt sensors that live-mirror another entity's
    state 1:1 -- including its extra attributes (e.g. an inverter's own
    diagnostic attributes on a power sensor), minus the handful of
    "standard" ones each mirror already defines itself (see
    _MIRROR_SKIP_ATTRIBUTES). A subclass sets self._source_entity_id in
    __init__ (None if there's nothing to mirror yet) before this class's
    async_added_to_hass runs.

    self._value_factor (default 1.0) multiplies the mirrored numeric value
    before the offset -- -1.0 for a power field whose "invert sign" option
    is ticked (see pv_properties.power_sign()).

    self._value_offset (default 0.0) is added to the mirrored numeric
    value only -- the mirrored attributes stay untouched. Added for
    PwMngtHubMirrorSensor's spot_electricity_price mirror specifically
    (Claus, 2026-10-15: his configured electricity-price surcharge has to
    show up here too, or the sensor display and PwMngt's own money
    calculations would disagree) -- every other mirror simply never sets
    it, so it stays a true 1:1 copy for them.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _value_factor: float = 1.0
    _value_offset: float = 0.0
    # Issue #131: a 0 right after the source's restart is ignored (the
    # battery's SoC, which battery_data would take for an empty battery).
    # TOTAL_INCREASING mirrors always ignore a drop then.
    _ignore_zero_after_restart: bool = False
    _last_value: float | None = None
    _back_since: datetime | None = None
    _source_was_down: bool = False

    async def async_added_to_hass(self) -> None:
        """Start mirroring the source entity's state, if one is configured."""
        await super().async_added_to_hass()

        if self._source_entity_id is None:
            return

        @callback
        def _handle_source_update(event) -> None:
            self._apply_source_state(event.data.get("new_state"))

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._source_entity_id], _handle_source_update
            )
        )
        self._apply_source_state(self.hass.states.get(self._source_entity_id))

    @callback
    def _apply_source_state(self, source_state) -> None:
        """Copy the source entity's state and extra attributes onto this
        entity."""
        if source_state is None or source_state.state in ("unknown", "unavailable"):
            self._source_was_down = True
            self._back_since = None
            self._show_unknown(source_state is not None)
        else:
            try:
                value = float(source_state.state) * self._value_factor + self._value_offset
            except ValueError:
                value = source_state.state
            if self._is_restart_glitch(value):
                LOGGER.debug(
                    "PwMngt: %s ignores %s from %s right after it was unavailable",
                    self.entity_id,
                    value,
                    self._source_entity_id,
                )
                self._show_unknown(True)
                self.async_write_ha_state()
                return
            self._source_was_down = False
            self._back_since = None
            if isinstance(value, float):
                self._last_value = value
            self._attr_native_value = value
            self._attr_available = True
            self._attr_extra_state_attributes = {
                key: value
                for key, value in source_state.attributes.items()
                if key not in _MIRROR_SKIP_ATTRIBUTES
            }
        self.async_write_ha_state()

    def _show_unknown(self, available: bool) -> None:
        self._attr_native_value = None
        self._attr_available = available
        self._attr_extra_state_attributes = {}

    def _is_restart_glitch(self, value) -> bool:
        """Issue #131: whether value is the source's restart rather than a
        reading, after the source was unknown/unavailable:
        - where _ignore_zero_after_restart (the SoC), a 0 until the source
          reports something else -- an empty battery right after an outage
          is far less likely than a restarting inverter;
        - a TOTAL_INCREASING counter dropping more than 10 % within
          _RESTART_GLITCH_SECONDS (Home Assistant would take it as a meter
          reset and add the whole value to the statistics again). A drop
          that stays longer is taken: then it is real, e.g. a daily
          counter's reset while the source was down."""
        if not self._source_was_down or self._last_value is None or not isinstance(value, float):
            return False
        if self._ignore_zero_after_restart:
            return value == 0 and self._last_value > 0
        description = getattr(self, "entity_description", None)
        if description is None or description.state_class != SensorStateClass.TOTAL_INCREASING:
            return False
        now = dt_util.utcnow()
        if self._back_since is None:
            self._back_since = now
        return (
            (now - self._back_since).total_seconds() <= _RESTART_GLITCH_SECONDS
            and value < self._last_value * _RESTART_DROP_FACTOR
        )


class PwMngtPvMirrorSensor(_PwMngtMirrorSensor):
    """A PwM PV-device sensor that live-mirrors another entity's state,
    where the source entity_id is picked by the user in Options -> Solar
    PV Plant (see PwM_PV_MIRROR_SENSORS above).

    zero_if_unconfigured (PV1/PV2/PV3 power only): default to 0 W,
    available, instead of staying "unavailable" forever when no source
    entity is configured -- a PV string that isn't installed genuinely
    reads 0, same reasoning as PwMngtPvSumSensor's own "missing source
    contributes 0" design.
    """

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        entity_map_key: str,
        zero_if_unconfigured: bool = False,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None
        self._attr_available = False

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._source_entity_id = entity_map.get(entity_map_key) or None
        self._value_factor = pv_properties.power_sign(entry, entity_map_key)
        self._ignore_zero_after_restart = entity_map_key == ENTITY_KEY_BATTERY_SOC
        if self._source_entity_id is None:
            if zero_if_unconfigured:
                # Not installed -- 0 W is the correct reading, not
                # "unknown".
                self._attr_native_value = 0.0
                self._attr_available = True
                return
            # Not picked yet (e.g. an entry created before this field
            # existed, or the user hasn't set it) -- nothing to mirror
            # until it's set via the integration's options ("Configure" ->
            # Power Management).
            LOGGER.warning(
                "PwMngt: no source entity configured for '%s' (set it under "
                "Options -> Solar PV Plant), it will stay unavailable",
                self.entity_description.key,
            )


class PwMngtHubMirrorSensor(_PwMngtMirrorSensor):
    """A PwM hub-device sensor that live-mirrors another entity's state,
    where the source entity_id is picked by the user in Options -> Solar
    PV Plant (see PwM_HUB_MIRROR_SENSORS above) -- same lookup pattern as
    PwMngtPvMirrorSensor, just on the Hub device instead of the PV device.
    """

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        entity_map_key: str,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = None
        self._attr_available = False

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._source_entity_id = entity_map.get(entity_map_key) or None
        if entity_map_key == ENTITY_KEY_SPOT_ELECTRICITY_PRICE:
            # Claus, 2026-10-15: show the price PwMngt actually calculates
            # money with (see hub_properties.electricity_price()), not
            # just the raw Strømligning value -- else this sensor and
            # PwMngt's own savings/battery numbers would quietly disagree.
            self._value_offset = (
                entry.options.get(CONF_ELECTRICITY_PRICE_SURCHARGE, 0.0) or 0.0
            )
        if self._source_entity_id is None:
            # Not picked yet (e.g. an entry created before this field
            # existed, or the user hasn't set it) -- nothing to mirror
            # until it's set via the integration's options ("Configure" ->
            # Power Management). The missing-Stromligning Repair (see
            # __init__.py) already flags the likely underlying cause.
            LOGGER.warning(
                "PwMngt: no source entity configured for '%s' (set it under "
                "Options -> Solar PV Plant), it will stay unavailable",
                self.entity_description.key,
            )


class PwMngtSalePriceSensor(SensorEntity):
    """Issue #86: see PwM_HUB_SALE_PRICE_SENSORS. Recalculated every
    quarter of an hour (the price is per hour, Strømligning may run in
    quarters) and whenever one of Strømligning's price sensors changes.
    Those sensors are found through the entity registry, which is only
    complete once Home Assistant has started -- so the subscription is
    made (again) then. The attribute "source" is the translation_key of
    the Strømligning sensor the price came from."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = None
        self._unsub_sources = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._handle_update, minute=[0, 15, 30, 45], second=5
            )
        )
        self.async_on_remove(async_at_started(self.hass, self._handle_started))
        self.async_on_remove(self._unsubscribe_sources)
        self._update()

    @callback
    def _handle_started(self, _hass: HomeAssistant) -> None:
        self._unsubscribe_sources()
        source_ids = hub_properties.sale_price_source_entity_ids(self.hass)
        if source_ids:
            self._unsub_sources = async_track_state_change_event(
                self.hass, source_ids, self._handle_update
            )
        self._update()

    @callback
    def _unsubscribe_sources(self) -> None:
        if self._unsub_sources is not None:
            self._unsub_sources()
            self._unsub_sources = None

    @callback
    def _handle_update(self, _event_or_now=None) -> None:
        self._update()

    @callback
    def _update(self) -> None:
        price, source = hub_properties.sale_price_now(self.hass, dt_util.now())
        self._attr_native_value = None if price is None else round(price, 4)
        self._attr_extra_state_attributes = {"source": source}
        self.async_write_ha_state()


class PwMngtPvSumSensor(SensorEntity):
    """A PwM PV-device sensor whose value is the live sum of several other
    configured entities' states (e.g. PV total = PV1 + PV2 + PV3 power),
    rather than a 1:1 mirror of a single entity.

    A component entity that's missing (not configured) or momentarily
    unavailable/unknown contributes 0 rather than making the whole sum
    unavailable -- a PV string legitimately reads 0 at night, and that
    shouldn't blank out the total.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        entity_map_keys: tuple[str, ...],
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None
        self._attr_available = False

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._source_entity_ids = [
            entity_map[key] for key in entity_map_keys if entity_map.get(key)
        ]
        if not self._source_entity_ids:
            LOGGER.warning(
                "PwMngt: no source entities configured for '%s' (set them "
                "under Options -> Solar PV Plant), it will stay unavailable",
                self.entity_description.key,
            )

    async def async_added_to_hass(self) -> None:
        """Start summing the configured source entities' states, if any."""
        await super().async_added_to_hass()

        if not self._source_entity_ids:
            return

        @callback
        def _handle_source_update(event) -> None:  # pylint: disable=unused-argument
            self._recompute()

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._source_entity_ids, _handle_source_update
            )
        )
        self._recompute()

    @callback
    def _recompute(self) -> None:
        """Re-sum the configured source entities' current states."""
        total = 0.0
        for entity_id in self._source_entity_ids:
            value = read_float_state(self.hass.states.get(entity_id))
            if value is not None:
                total += value
        self._attr_native_value = total
        self._attr_available = True
        self.async_write_ha_state()

class PwMngtGridSplitSensor(SensorEntity):
    """A PwM PV-device sensor whose value is a live, sign-based split of a
    single other configured entity's state (e.g. Grid import power = Grid
    power when positive, else 0; Grid export power = -Grid power when
    negative, else 0).

    Unlike PwMngtPvSumSensor, this stays unavailable whenever its single
    source is unavailable/unknown -- there's nothing meaningful to default
    to for a 1:1 derived value.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        entity_map_key: str,
        split_fn: Callable[[float], float],
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None
        self._attr_available = False
        self._split_fn = split_fn

        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._source_entity_id = entity_map.get(entity_map_key) or None
        # The split assumes Grid power positive = buying -- see
        # pv_properties.power_sign().
        self._sign = pv_properties.power_sign(entry, entity_map_key)
        if not self._source_entity_id:
            LOGGER.warning(
                "PwMngt: no source entity configured for '%s' (set it under "
                "Options -> Solar PV Plant), it will stay unavailable",
                self.entity_description.key,
            )

    async def async_added_to_hass(self) -> None:
        """Start tracking the configured source entity's state, if any."""
        await super().async_added_to_hass()

        if not self._source_entity_id:
            return

        @callback
        def _handle_source_update(event) -> None:  # pylint: disable=unused-argument
            self._recompute()

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._source_entity_id], _handle_source_update
            )
        )
        self._recompute()

    @callback
    def _recompute(self) -> None:
        """Re-derive the split value from the source entity's current state."""
        value = read_float_state(self.hass.states.get(self._source_entity_id))
        if value is None:
            self._attr_available = False
            self.async_write_ha_state()
            return
        self._attr_native_value = self._split_fn(value * self._sign)
        self._attr_available = True
        self.async_write_ha_state()

class PwMngtTenantsPowerSensor(SensorEntity):
    """Issue #187: Main meter power minus Grid power (W, both normalized
    to positive = buying via pv_properties.power_sign()) -- what the
    tenants behind the main meter use. Unavailable while either source
    is; signed, see PwM_PV_TENANTS_POWER_SENSOR. With the main meter and
    the inverter's meter being the same meter it simply reads about 0."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SensorEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None
        self._attr_available = False
        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._main_entity_id = entity_map.get(ENTITY_KEY_MAIN_METER_POWER) or None
        self._grid_entity_id = entity_map.get(ENTITY_KEY_GRID_POWER) or None
        self._main_sign = pv_properties.power_sign(entry, ENTITY_KEY_MAIN_METER_POWER)
        self._grid_sign = pv_properties.power_sign(entry, ENTITY_KEY_GRID_POWER)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not self._main_entity_id or not self._grid_entity_id:
            return

        @callback
        def _handle_source_update(event) -> None:  # pylint: disable=unused-argument
            self._recompute()

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._main_entity_id, self._grid_entity_id], _handle_source_update
            )
        )
        self._recompute()

    @callback
    def _recompute(self) -> None:
        main = read_float_state(self.hass.states.get(self._main_entity_id))
        grid = read_float_state(self.hass.states.get(self._grid_entity_id))
        if main is None or grid is None:
            self._attr_available = False
        else:
            self._attr_native_value = round(main * self._main_sign - grid * self._grid_sign, 1)
            self._attr_available = True
        self.async_write_ha_state()


# Decimals of an energy-integration sensor's state (kWh). The display
# uses suggested_display_precision; this only keeps the stored state
# from carrying float noise.
_STATE_DECIMALS = 4


class PwMngtEnergyIntegrationSensor(RestoreEntity, SensorEntity):
    """A PwM PV-device sensor that integrates a power (W) source sensor
    over time into a cumulative energy (kWh) total, using a left-Riemann-sum
    approximation (same method as Home Assistant's built-in "Integration -
    Riemann sum" helper: `platform: integration`, method: left,
    unit_prefix: k; only the state is rounded, never the running total).

    The accumulated total survives Home Assistant restarts via
    RestoreEntity; only the elapsed-time baseline resets on restart (the
    next source update after a restart just re-anchors the clock, it
    doesn't add a spurious chunk of energy for the downtime).
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: SensorEntityDescription,
        entry: ConfigEntry,
        source_split_key: str,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = 0.0
        self._attr_available = False
        # unique_id of the PwMngt PV sensor this integrates (one of
        # PwM_PV_SPLIT_SENSORS, or pv_direct_consumption for a derived
        # pv_total_consumption) -- resolved to an entity_id in
        # _start_source_tracking().
        self._source_unique_id = f"{entry.entry_id}_pv_{source_split_key}"
        self._source_entity_id: str | None = None
        self._last_source_value: float | None = None
        self._last_update_time = None
        # The running total, unrounded (issue #77): rounding it to 2
        # decimals on every source update dropped each step below
        # 0.005 kWh -- e.g. 100 W for 10 s is 0.0003 kWh, so a sensor at
        # 100 W never counted at all, while ~1 kW steps were rounded up.
        # Only the state shown is rounded (_STATE_DECIMALS).
        self._total = 0.0

    async def async_added_to_hass(self) -> None:
        """Restore the accumulated total, then start integrating."""
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        value = read_float_state(last_state)
        if value is not None:
            self._set_total(value)
        self._attr_available = True
        self.async_write_ha_state()

        if not self._start_source_tracking():
            # First-ever setup: the split sensor is added in the same batch
            # and may not be in the entity registry yet -- retry once,
            # same pattern as PwMngtText's _start_visibility_tracking.
            @callback
            def _retry(_now) -> None:
                if not self._start_source_tracking():
                    LOGGER.warning(
                        "Could not find the source sensor (unique_id %s) for "
                        "%s; it will not integrate anything",
                        self._source_unique_id,
                        self.entity_id,
                    )

            self.async_on_remove(async_call_later(self.hass, 2, _retry))

    def _start_source_tracking(self) -> bool:
        """Resolve the source split sensor through the entity registry
        and start tracking it. False if it isn't registered yet."""
        source_entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, self._source_unique_id
        )
        if not source_entity_id:
            return False
        self._source_entity_id = source_entity_id

        @callback
        def _handle_source_update(event) -> None:
            self._integrate(event.data.get("new_state"))

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [source_entity_id], _handle_source_update
            )
        )
        # Pick up whatever the source already reports right now (in case we
        # missed its own startup state-write due to add-order), so the
        # elapsed-time baseline is anchored immediately rather than waiting
        # for the source's next real update.
        self._integrate(self.hass.states.get(source_entity_id))
        return True

    @callback
    def _integrate(self, new_state) -> None:
        """Add the elapsed contribution of the source's *previous* value
        (left Riemann sum) since the last time we saw it change."""
        now = dt_util.utcnow()

        value = read_float_state(new_state)
        if value is None:
            self._last_source_value = None
            self._last_update_time = now
            return

        if self._last_source_value is not None and self._last_update_time is not None:
            elapsed_hours = (now - self._last_update_time).total_seconds() / 3600
            self._set_total(self._total + (self._last_source_value * elapsed_hours) / 1000)
            self._attr_available = True
            self.async_write_ha_state()

        self._last_source_value = value
        self._last_update_time = now

    def _set_total(self, total: float) -> None:
        self._total = total
        self._attr_native_value = round(total, _STATE_DECIMALS)


class PwMngtDailyEnergyIntegrationSensor(PwMngtEnergyIntegrationSensor):
    """PwMngtEnergyIntegrationSensor that starts again from 0 at local
    midnight -- today's kWh (issue #77). TOTAL_INCREASING, so the drop to 0
    is a new meter cycle to the Recorder, not a negative reading. A value
    restored from before today (HA was down over midnight) starts at 0
    too."""

    # The restored value was from before today -- see async_added_to_hass().
    _restored_from_earlier_day = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and (
            dt_util.as_local(last_state.last_updated).date() != dt_util.now().date()
        ):
            self._restored_from_earlier_day = True
            self._reset()

        @callback
        def _midnight(_now) -> None:
            self._end_of_day()

        self.async_on_remove(
            async_track_time_change(self.hass, _midnight, hour=0, minute=0, second=0)
        )

    @callback
    def _end_of_day(self) -> None:
        self._reset()

    @callback
    def _reset(self) -> None:
        self._set_total(0.0)
        self.async_write_ha_state()


class PwMngtDailyEnergyLastPeriodSensor(LastPeriodMixin, PwMngtDailyEnergyIntegrationSensor):
    """Issue #151: a daily total with last_period -- yesterday's total, set
    at midnight. After a restart over midnight the restored last_period
    belongs to an older day, so it is filled from statistics instead."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = None if self._restored_from_earlier_day else await self.async_get_last_state()
        self._async_init_last_period(last_state, "today")
        self.async_write_ha_state()

    @callback
    def _end_of_day(self) -> None:
        self._set_last_period(self._total)
        self._reset()
