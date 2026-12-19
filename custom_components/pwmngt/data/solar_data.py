"""Solar data: PV-forecast figures for parts of today/tomorrow (the
solar_data sensor's attributes) plus the battery nightly target (its own
sensor), all from one calculation.

Port of Claus's Node-RED function "Strøm beregninger" (subflow "Sol
prognose i dag", instanced on tab "Ha data - opsætning"), from Claus's
export dated 30-09-2026 -- Claus's version is the reference.

    Node-RED sensor                     PwMngt
    sensor.batteri_target               sensor battery_nightly_target
    sensor.solproduktion_8_16           solar_data: pv_forecast_8_16_today
    sensor.solproduktion_imorgen_8_16   solar_data: pv_forecast_8_16_tomorrow
    (internal)                          solar_data: pv_forecast_17_21_today
    sensor.udsving_60min                sensor pv_big_shifts_last_60min

PV big shifts last 60 min: a separate Node-RED flow ("Antal store skift i
PV produktion den seneste time"), sampled by this coordinator -- see
data/pv_shift_data.py for the actual shift-detection logic and
PwMngtSolarDataCoordinator's _sample_pv_shift() below for its 10-second
sampling. Its own sensor (issue #156, Claus 2026-12-02), so it can be put
on a dashboard and shown as a history graph -- an attribute can't.

Battery nightly target: the battery charge (in %) needed to cover the
evening/night, i.e.
    (night consumption - PV forecast 17-21 today) x 1.07
converted to % of the battery, + the battery's minimum SoC, kept within
minimum SoC-95. "Night consumption"
is consumption_data's nighttime_average (Node-RED:
sensor.spidstimer_nat_17_06_snit) -- DIFF (Claus, 2026-11-03): its
nighttime_average_adjusted, without the car chargers' consumption in the
same hours, since the battery is never meant to cover a car charge (plain
nighttime_average while the adjusted one has no data). It stays a sensor of its own (not an
attribute): it's a key control value other parts react to (see
data/battery_data.py) and worth graphing.

Claus's own change (2026-10-14): Node-RED's formula had a second term,
"+ (night consumption - tomorrow's forecast), only if tomorrow's
forecast is below night consumption" -- topping up tonight's target to
also cover a poor-solar day tomorrow. Dropped: "vi skal ikke gemme
strøm til dagen efter" -- the target now only looks at tonight's own
17-06 window, confirmed against Claus's actual Node-RED source (the
function reads "sensor.spidstimer_nat_17_06_snit" for night
consumption, but compared it against *tomorrow's whole-day* forecast
total for that second term -- not a 17-06 figure at all, which is what
made it balloon on a day with a poor PV forecast for tomorrow).

The hourly figures come from the forecast entities picked on the Solar PV
Plant page (ENTITY_KEY_PV_FORECAST_TODAY/_TOMORROW) -- specifically their
"detailedHourly" attribute, which Solcast PV Forecast provides. Another
forecast integration without that attribute leaves everything unknown
(Node-RED stopped with "Solcast-forecast mangler" the same way).

Deliberate differences from Node-RED (each marked "DIFF" below):
- An hour is matched on its "period_start" time, not on its position in
  the list. Node-RED used list position = hour, which is off by one hour
  on the two daylight-saving days (23/25 entries).
- Node-RED's PV correction factor ("Solprognose_faktor", from
  sensor.sol_produktion) isn't ported: it was calculated but -- by Claus's
  own comments ("ligenu kører vi uden at ændre på prognose") -- not applied
  to any output. The inputs only used for it (sensor.sol_produktion,
  sensor.dagtimer_8_16_snit) aren't read.
- Battery size "None" (no battery) gives an unknown target instead of
  Node-RED's NaN.
- The "+ 5" (and the floor of 5) is the battery's minimum SoC from
  select.<pv>_battery_min_soc instead (pv_properties.battery_min_soc(),
  default 5): the target is the energy needed *on top of* what the battery
  can't deliver. Claus's Growatt batteries stop at 10 % (Claus,
  27-10-2026).

Triggers: every 20 minutes from 08:00 to 21:00, daily at 06:00, whenever
today's forecast entity is updated (state or attributes -- Solcast
refreshes its forecast a few times a day), and when Battery size or
Battery minimum SoC changes.
Plus once shortly after startup, so the values aren't unknown until the
next scheduled run. Node-RED: inject "Opdater hver 20. minut 8-21" (its
cron "*/20 8-20 * * *" actually stopped at 20:40; 21:00 added here to match
the node's name, Kasper 2026-09-28), inject "Kør 1 gang kl. 6 hver dag",
"Forecast PV1 i dag" (server-state-changed on
sensor.solcast_pv_forecast_forecast_today, via a 200 ms delay) and
"Batteri størrelse".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import event
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTITY_MAP,
    DEFAULT_BATTERY_FACTOR,
    DOMAIN,
    ENTITY_KEY_PV_FORECAST_TODAY,
    ENTITY_KEY_PV_FORECAST_TOMORROW,
)
from ..devices import pv_device_info
from ..helpers.state_helper import read_float_state
from ..properties import pv_properties
from . import DATA_SENSOR_STATE
from .pv_shift_data import PvShiftState, step_pv_shift_detection

LOGGER = logging.getLogger(__name__)

KEY_BATTERY_NIGHTLY_TARGET = "battery_nightly_target"
# Issue #136: the numbers behind the target, shown as attributes on Battery
# nightly target so the battery ring card can explain it.
KEY_BATTERY_NIGHTLY_TARGET_BASIS = "battery_nightly_target_basis"
# Issue #59: tomorrow's forecast (kWh, Solcast's normal estimate) for each
# hour 06, 07 ... 16 -- a list, read by data/battery_charge_decision.py.
KEY_PV_FORECAST_HOURLY_6_17_TOMORROW = "pv_forecast_hourly_6_17_tomorrow"
# Issue #167: the same for today -- read by data/battery_plan.py's SoC
# estimate (via data/battery_data.py).
KEY_PV_FORECAST_HOURLY_6_17_TODAY = "pv_forecast_hourly_6_17_today"
PV_FORECAST_DAY_HOURS = range(6, 17)

# Old key="udsving_60min" (sensor.udsving_60min) -- see data/pv_shift_data.py.
KEY_PV_BIG_SHIFTS_LAST_60MIN = "pv_big_shifts_last_60min"

# ---------------------------------------------------------------------------
# solar_data attributes: forecast PV energy (kWh) for a part of the day,
# local clock hours "from-to" (to not included).
# ---------------------------------------------------------------------------

PwM_SOLAR_DATA_ATTRIBUTES: dict[str, tuple[str, int, int] | tuple[str, int, int, str]] = {
    # 17-21 today. Not a Node-RED sensor -- the figure the target is
    # built from, shown for transparency.
    "pv_forecast_17_21_today": ("today", 17, 21),
    # 08-16 today. Old: sensor.solproduktion_8_16 (Claus). Read by
    # Claus's "Beregning" (tab "Automatik Styring").
    "pv_forecast_8_16_today": ("today", 8, 16),
    # 08-16 tomorrow. Old: sensor.solproduktion_imorgen_8_16 (Claus).
    # Read by Claus's "Skal batteri lades".
    "pv_forecast_8_16_tomorrow": ("tomorrow", 8, 16),
    # 08-16 tomorrow, Solcast's pessimistic estimate (estimate10). Not a
    # Node-RED sensor -- issue #43: the charge decision takes the middle
    # between this and pv_forecast_8_16_tomorrow.
    "pv_forecast_8_16_tomorrow_p10": ("tomorrow", 8, 16, "pv_estimate10"),
    # 17-21 tomorrow. Not a Node-RED sensor -- issue #50: the charge
    # decision takes it off the evening hours tonight's grid charge covers.
    "pv_forecast_17_21_tomorrow": ("tomorrow", 17, 21),
}

PwM_SOLAR_DATA_SENSORS: list[SensorEntityDescription] = [
    # New -- groups what Node-RED wrote as separate sensors (see the
    # module docstring). Attribute-only, so its state is DATA_SENSOR_STATE.
    SensorEntityDescription(
        key="solar_data",
        name="Solar data",
        icon="mdi:solar-power-variant-outline",
        # Diagnostic, like consumption_data.py's own attribute-only
        # "_data" sensor (Claus, 19-10-2026: this was the odd one out,
        # showing up under "Sensors" instead of "Diagnostic" -- same fix
        # as savings_data.py's just got).
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
]

PwM_BATTERY_NIGHTLY_TARGET_SENSORS: list[SensorEntityDescription] = [
    # Old key="batteri target" (sensor.batteri_target), from Node-RED.
    SensorEntityDescription(
        key=KEY_BATTERY_NIGHTLY_TARGET,
        name="Battery nightly target",
        icon="mdi:battery-clock-outline",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="%",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
]

PwM_PV_BIG_SHIFTS_SENSORS: list[SensorEntityDescription] = [
    # Old key="udsving_60min" (sensor.udsving_60min), from Node-RED. Until
    # issue #156 a solar_data attribute. No state_class on purpose (Claus
    # 2026-12-02): no long-term statistics, only Recorder's normal history
    # -- the count is only interesting for the last days. The unit is what
    # makes Home Assistant draw it as a line graph; without a unit or
    # state_class it shows as a text timeline. The unit comes from
    # strings.json (entity.sensor.<key>.unit_of_measurement); Home
    # Assistant always takes it from English, like the entity names.
    SensorEntityDescription(
        key=KEY_PV_BIG_SHIFTS_LAST_60MIN,
        name="PV big shifts last 60 min",
        icon="mdi:weather-partly-cloudy",
        suggested_display_precision=0,
    ),
]

# Legacy entities replaced by solar_data's attributes, removed from the
# entity registry on setup -- see async_remove_legacy_solar_entities().
_LEGACY_UNIQUE_ID_SUFFIXES: list[str] = [
    "pv_pv_forecast_daytime_today",     # 11-16 today, not ported
    "pv_pv_forecast_daytime_tomorrow",  # not ported, see the module docstring
]

# Node-RED fallbacks / limits.
_DEFAULT_NIGHT_CONSUMPTION = 5.0   # "|| 5" when the average is missing or 0
_MIN_NIGHT_CONSUMPTION = 2.0       # used when the average is negative
_TARGET_CEILING = 95

# Triggers.
_PERIODIC_HOURS = list(range(8, 21))   # Node-RED cron "*/20 8-20 * * *"
_PERIODIC_MINUTES = [0, 20, 40]
_LAST_PERIODIC_HOUR = 21               # plus 21:00, see the module docstring
_DAILY_HOUR = 6                        # Node-RED cron "00 06 * * *"
_STARTUP_DELAY_SECONDS = 10
_PV_SHIFT_SAMPLE_INTERVAL = timedelta(seconds=10)


@callback
def async_remove_legacy_solar_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the entities solar_data replaces from the entity registry,
    so they don't linger as "unavailable" forever."""
    registry = er.async_get(hass)
    for suffix in _LEGACY_UNIQUE_ID_SUFFIXES:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}"
        )
        if entity_id:
            LOGGER.info("PwMngt: removing legacy solar entity %s", entity_id)
            registry.async_remove(entity_id)


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


def _js_round(value: float, decimals: int = 0) -> float:
    """Round like JavaScript's toFixed(): half up, on the number's exact
    binary value (so 3.85, stored as 3.8499999..., gives 3.8). Python's
    round() rounds half to even instead."""
    quantum = Decimal(1).scaleb(-decimals)
    return float(Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP))


def sum_pv_forecast(
    detailed_hourly: list[dict[str, Any]],
    start_hour: int,
    end_hour: int,
    key: str = "pv_estimate",
) -> float:
    """Forecast PV energy (kWh) from start_hour up to (not including)
    end_hour, from Solcast's "detailedHourly" list. Node-RED: beregn_pv().

    `key` defaults to "pv_estimate" (the median estimate) -- the only
    value this function's original callers ever needed. Data/battery_
    sell_decision.py also calls this with key="pv_estimate10" (Solcast's
    P10/"safe" estimate), for its own sumPeriode() port -- same per-hour
    summing, just a different field on each entry.

    DIFF: an entry's hour is taken from its "period_start" (local time), not
    from its position in the list -- see the module docstring. An entry
    without a readable period_start falls back to its position."""
    total = 0.0
    for index, entry in enumerate(detailed_hourly):
        if not isinstance(entry, dict):
            continue
        hour = index
        period_start = entry.get("period_start")
        if period_start is not None:
            parsed = (
                period_start
                if isinstance(period_start, datetime)
                else dt_util.parse_datetime(str(period_start))
            )
            if parsed is not None:
                hour = dt_util.as_local(parsed).hour
        estimate = entry.get(key)
        if start_hour <= hour < end_hour and estimate is not None:
            try:
                total += float(estimate)
            except (TypeError, ValueError):
                continue
    return total


@dataclass
class SolarInputs:
    night_consumption: float | None  # consumption_data nighttime_average (kWh)
    battery_size_kwh: float | None   # None = no battery / unknown
    battery_min_soc: float           # % the battery is discharged to
    today_hourly: list[dict[str, Any]]
    tomorrow_hourly: list[dict[str, Any]]
    # Issue #129: pv_properties.battery_factor() (was TARGET_MARGIN).
    battery_factor: float = DEFAULT_BATTERY_FACTOR


def calculate_solar_data(inputs: SolarInputs) -> dict[str, float | None]:
    """One run of Node-RED's "Strøm beregninger". Returns every
    PwM_SOLAR_DATA_ATTRIBUTES value plus KEY_BATTERY_NIGHTLY_TARGET
    (None = unknown)."""
    hourly = {"today": inputs.today_hourly, "tomorrow": inputs.tomorrow_hourly}
    values: dict[str, float | None] = {
        key: _js_round(sum_pv_forecast(hourly[day], start, end, *estimate), 1)
        for key, (day, start, end, *estimate) in PwM_SOLAR_DATA_ATTRIBUTES.items()
    }

    values[KEY_PV_FORECAST_HOURLY_6_17_TOMORROW] = [
        round(sum_pv_forecast(inputs.tomorrow_hourly, hour, hour + 1), 2)
        for hour in PV_FORECAST_DAY_HOURS
    ]
    values[KEY_PV_FORECAST_HOURLY_6_17_TODAY] = [
        round(sum_pv_forecast(inputs.today_hourly, hour, hour + 1), 2)
        for hour in PV_FORECAST_DAY_HOURS
    ]

    night = inputs.night_consumption
    # Node-RED: parseFloat(...) || 5 -- missing *and* exactly 0 both give 5.
    if not night:
        night = _DEFAULT_NIGHT_CONSUMPTION
    # Guards against a data error in the average (Node-RED comment).
    if night <= 0:
        night = _MIN_NIGHT_CONSUMPTION

    # Unrounded, as in Node-RED.
    pv_17_21_today = sum_pv_forecast(inputs.today_hourly, 17, 21)
    target_kwh = (night - pv_17_21_today) * inputs.battery_factor
    if target_kwh <= 0:
        target_kwh = 0.0
    # Node-RED's own second term ("+ night - tomorrow's forecast, only if
    # tomorrow's forecast is below night consumption") is dropped -- see
    # the module docstring. Only tonight's own 17-06 window counts now.

    target: float | None = None
    if inputs.battery_size_kwh:
        # DIFF: Node-RED's "+ 5" is the battery's minimum SoC.
        battery = target_kwh / inputs.battery_size_kwh * 100 + inputs.battery_min_soc
        battery = min(max(battery, inputs.battery_min_soc), _TARGET_CEILING)
        target = _js_round(battery)
    values[KEY_BATTERY_NIGHTLY_TARGET] = target
    values[KEY_BATTERY_NIGHTLY_TARGET_BASIS] = {
        "night_consumption": round(night, 2),
        "pv_17_21_today": round(pv_17_21_today, 2),
        "battery_factor": round(inputs.battery_factor, 3),
        "target_kwh": round(target_kwh, 2),
        "battery_min_soc": inputs.battery_min_soc,
        "battery_size": inputs.battery_size_kwh,
        "target_ceiling": _TARGET_CEILING,
    }
    return values


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


class PwMngtSolarDataCoordinator(DataUpdateCoordinator[dict[str, float | None]]):
    """Runs calculate_solar_data() on the Node-RED schedule and hands the
    result to solar_data and Battery nightly target. No polling
    (update_interval=None) -- every run is triggered explicitly."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="PwMngt solar data",
            update_interval=None,
        )
        self._entry = entry
        entity_map = entry.options.get(CONF_ENTITY_MAP, {})
        self._today_entity_id = entity_map.get(ENTITY_KEY_PV_FORECAST_TODAY) or None
        self._tomorrow_entity_id = entity_map.get(ENTITY_KEY_PV_FORECAST_TOMORROW) or None
        self._unsubscribers: list = []
        self._battery_selects_unsub = None
        self._startup_unsub = None
        self.data = {}
        self._pv_total_entity_id: str | None = None
        self._pv_shift_state = PvShiftState()

    async def _async_update_data(self) -> dict[str, float | None]:
        """Only used by a manual refresh (e.g. homeassistant.update_entity):
        recalculate now, or keep the last values when the forecast isn't
        available."""
        inputs = self._read_inputs()
        if inputs is None:
            return self.data or {}
        return self._with_pv_big_shifts(calculate_solar_data(inputs))

    @callback
    def async_start(self) -> None:
        """Subscribe to the triggers and schedule a first run."""
        self._unsubscribers.append(
            event.async_track_time_change(
                self.hass, self._handle_trigger,
                hour=_PERIODIC_HOURS, minute=_PERIODIC_MINUTES, second=0,
            )
        )
        self._unsubscribers.append(
            event.async_track_time_change(
                self.hass, self._handle_trigger,
                hour=[_DAILY_HOUR, _LAST_PERIODIC_HOUR], minute=0, second=0,
            )
        )
        # Any update of today's forecast -- attribute-only ones too, since
        # Solcast's refresh may leave the day total unchanged while the
        # hourly detail moves (Node-RED: "output only on state change" off).
        if self._today_entity_id:
            self._unsubscribers.append(
                event.async_track_state_change_event(
                    self.hass, [self._today_entity_id], self._handle_trigger
                )
            )
        # The Battery size select and consumption_data are set up alongside
        # this, so they may not be registered yet -- subscribe and run once
        # a little later (and only after Home Assistant has started).
        if self.hass.is_running:
            self._unsubscribers.append(
                event.async_call_later(self.hass, _STARTUP_DELAY_SECONDS, self._handle_startup)
            )
        else:
            # A listen_once listener removes itself when it fires, and
            # removing it again on unload makes Home Assistant log an error
            # -- so it is only removed while still waiting.
            self._startup_unsub = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, self._handle_startup
            )
        self._unsubscribers.append(
            event.async_track_time_interval(
                self.hass, self._sample_pv_shift, _PV_SHIFT_SAMPLE_INTERVAL
            )
        )

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()
        if self._startup_unsub is not None:
            self._startup_unsub()
            self._startup_unsub = None
        if self._battery_selects_unsub is not None:
            self._battery_selects_unsub()
            self._battery_selects_unsub = None

    @callback
    def _handle_startup(self, _event_or_time=None) -> None:
        self._startup_unsub = None
        # Battery size and Battery minimum SoC both change the target.
        battery_select_ids = [
            entity_id
            for entity_id in (
                pv_properties.battery_size_entity_id(self.hass, self._entry),
                pv_properties.battery_min_soc_entity_id(self.hass, self._entry),
            )
            if entity_id
        ]
        if battery_select_ids and self._battery_selects_unsub is None:
            self._battery_selects_unsub = event.async_track_state_change_event(
                self.hass, battery_select_ids, self._handle_trigger
            )
        self._run()
        self._sample_pv_shift()

    @callback
    def _handle_trigger(self, _event_or_time=None) -> None:
        self._run()

    @callback
    def _run(self) -> None:
        inputs = self._read_inputs()
        if inputs is None:
            return
        self.async_set_updated_data(self._with_pv_big_shifts(calculate_solar_data(inputs)))

    def _with_pv_big_shifts(self, data: dict[str, Any]) -> dict[str, Any]:
        """The forecast result plus the latest PV big shifts count, which
        _sample_pv_shift() keeps in the same data -- otherwise every
        forecast run would turn that sensor "unknown" until the next
        10-second sample."""
        return {
            **data,
            KEY_PV_BIG_SHIFTS_LAST_60MIN: (self.data or {}).get(KEY_PV_BIG_SHIFTS_LAST_60MIN),
        }

    def _read_inputs(self) -> SolarInputs | None:
        """None when the forecast (with its hourly detail) isn't available
        -- the sensors then keep their last values, as in Node-RED."""
        today = self.hass.states.get(self._today_entity_id) if self._today_entity_id else None
        tomorrow = self.hass.states.get(self._tomorrow_entity_id) if self._tomorrow_entity_id else None
        today_hourly = today.attributes.get("detailedHourly") if today else None
        tomorrow_hourly = tomorrow.attributes.get("detailedHourly") if tomorrow else None
        # tomorrow's own total forecast (read_float_state(tomorrow)) isn't
        # needed for the target calculation anymore -- see the module
        # docstring -- but its presence still gates readiness below, same
        # as before: no total yet usually means Solcast hasn't published
        # tomorrow's forecast at all.
        if (
            not isinstance(today_hourly, list)
            or not isinstance(tomorrow_hourly, list)
            or read_float_state(tomorrow) is None
        ):
            LOGGER.debug(
                "PwMngt: solar data skipped -- no hourly forecast "
                "(\"detailedHourly\") on the PV forecast entities"
            )
            return None

        return SolarInputs(
            night_consumption=self._read_night_consumption(),
            battery_size_kwh=self._read_battery_size(),
            battery_min_soc=pv_properties.battery_min_soc(self.hass, self._entry),
            today_hourly=today_hourly,
            tomorrow_hourly=tomorrow_hourly,
            battery_factor=pv_properties.battery_factor(self.hass, self._entry),
        )

    @callback
    def _sample_pv_shift(self, _now=None) -> None:
        """10-second sample tick for data/pv_shift_data.py -- resolves
        PV total's entity_id lazily (it's a PwMngt-computed sensor, not
        in entity_map, so it may not be registered yet on the very first
        tick), feeds its current value through step_pv_shift_detection(),
        and merges the resulting count into solar_data's attributes.
        """
        entity_id = self._pv_total_entity_id or pv_properties.pv_total_entity_id(
            self.hass, self._entry
        )
        if entity_id is None:
            return
        self._pv_total_entity_id = entity_id

        production = read_float_state(self.hass.states.get(entity_id))
        if production is None:
            return

        self._pv_shift_state, big_shifts = step_pv_shift_detection(
            self._pv_shift_state, production, dt_util.utcnow()
        )
        self.async_set_updated_data(
            {**(self.data or {}), KEY_PV_BIG_SHIFTS_LAST_60MIN: big_shifts}
        )

    @property
    def pv_shift_state(self) -> PvShiftState:
        return self._pv_shift_state

    @callback
    def restore_pv_shift_state(self, state: PvShiftState) -> None:
        """Pick up the shift detection where it left off before a restart
        (see data/pv_shift_data.py). Called by the solar_data sensor."""
        self._pv_shift_state = state

    def _read_night_consumption(self) -> float | None:
        """consumption_data's nighttime_average_adjusted (without the car
        chargers), falling back to the plain nighttime_average while the
        adjusted one has no data -- see the module docstring."""
        entity_id = pv_properties.consumption_data_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return None
        value = state.attributes.get("nighttime_average_adjusted")
        if value is None:
            value = state.attributes.get("nighttime_average")
        try:
            return None if value is None else float(value)
        except (TypeError, ValueError):
            return None

    def _read_battery_size(self) -> float | None:
        entity_id = pv_properties.battery_size_entity_id(self.hass, self._entry)
        size = read_float_state(self.hass.states.get(entity_id)) if entity_id else None
        return size if size else None


class _PwMngtSolarEntity(CoordinatorEntity[PwMngtSolarDataCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PwMngtSolarDataCoordinator,
        description: SensorEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_pv_{description.key}"
        self._attr_device_info = pv_device_info(entry)

    @property
    def available(self) -> bool:
        # Never "unavailable" just because nothing has run yet.
        return True


@dataclass
class PwMngtPvShiftStoredData(ExtraStoredData):
    """The PV shift detection state across restarts -- see
    data/pv_shift_data.py."""

    state: PvShiftState

    def as_dict(self) -> dict[str, Any]:
        return self.state.as_dict()


class PwMngtSolarDataSensor(RestoreEntity, _PwMngtSolarEntity):
    """The PV device's solar_data sensor: PwM_SOLAR_DATA_ATTRIBUTES as
    attributes (None until the first run), DATA_SENSOR_STATE as state.
    Also stores the coordinator's PV shift detection state, so the
    PV big shifts last 60 min count survives a restart."""

    @property
    def extra_restore_state_data(self) -> PwMngtPvShiftStoredData:
        return PwMngtPvShiftStoredData(self.coordinator.pv_shift_state)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        restored = await self.async_get_last_extra_data()
        if restored is None:
            return
        try:
            state = PvShiftState.from_dict(restored.as_dict())
        except (KeyError, TypeError, ValueError):
            LOGGER.warning("PwMngt: could not restore the PV shift history -- starting over")
            return
        self.coordinator.restore_pv_shift_state(state)

    @property
    def native_value(self) -> str:
        # Attribute-only "_data" sensor -- see DATA_SENSOR_STATE in
        # data/__init__.py.
        return DATA_SENSOR_STATE

    @property
    def extra_state_attributes(self) -> dict[str, float | None]:
        data = self.coordinator.data or {}
        attributes = {key: data.get(key) for key in PwM_SOLAR_DATA_ATTRIBUTES}
        for key in (KEY_PV_FORECAST_HOURLY_6_17_TOMORROW, KEY_PV_FORECAST_HOURLY_6_17_TODAY):
            attributes[key] = data.get(key)
        return attributes


class PwMngtPvBigShiftsSensor(_PwMngtSolarEntity):
    """The PV device's PV big shifts last 60 min sensor: the number of
    completed big PV shifts within the last hour (data/pv_shift_data.py).
    Unknown until the first 10-second sample."""

    @property
    def native_value(self) -> int | None:
        return (self.coordinator.data or {}).get(KEY_PV_BIG_SHIFTS_LAST_60MIN)


class PwMngtBatteryNightlyTargetSensor(_PwMngtSolarEntity):
    """The PV device's Battery nightly target sensor (%). Unknown until the
    first run, or while Battery size is "None"."""

    @property
    def native_value(self) -> float | None:
        return (self.coordinator.data or {}).get(KEY_BATTERY_NIGHTLY_TARGET)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict((self.coordinator.data or {}).get(KEY_BATTERY_NIGHTLY_TARGET_BASIS) or {})
