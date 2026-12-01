"""Grid purchase cost -- what the electricity bought from the grid has
cost in DKK (issue #150, Kasper/Claus 2026-12-01).

No Node-RED counterpart. Claus's closest function, "Beregn indkøbspris med
og uden PV" (tab "Data indsamler 2.0"), only keeps running totals since
the start, booked once an hour, and is already ported as
purchase_price_real in savings_data.py. It also added the grid-charged
share of the battery's discharge on top of what was bought, so a night
charge counted twice. This module counts what was bought, once, at the
hour it was bought -- the electricity bill:

- every rise in PwM PV's "Energy import" (kWh) -- or, issue #152, its
  "Main meter energy import" when the optional field Main meter power is
  picked (the purchase at the main board, e.g. a rental unit included) --
  x the current price
  (hub_properties.electricity_price(), Strømligning + surcharge -- the
  same price the savings use), booked continuously, not once an hour
- everything bought counts, the battery's grid charging included; sales
  are not subtracted
- a rise is booked at the price that was in force while it happened: the
  price is cached and a change of the price sensor books the rise so far
  at the old price before the new one takes over

Node-RED sensor -> PwMngt:

| Node-RED sensor | PwMngt |
|---|---|
| (none) | sensor "Grid purchase cost" (hub "PwM", since installation) |
| (none) | sensors "Grid purchase cost today / this month / this year" |

The running total only rises (state_class "total" without last_reset --
Home Assistant allows no other state class with monetary, see #84). The
period sensors are the total now minus the total at the period's start,
state_class "total" with last_reset at the period start, like the savings
periods in #53. The ledger (total, the counter's last reading, the period
baselines) survives a restart via extra_restore_state_data, so nothing is
counted twice. Each period sensor also has last_period (issue #151) --
what the previous period ended at, kept in the ledger when it rolls over.
Counter drops are handled by savings_data.read_counter_delta()
(a small drop is noise, a drop below half is a reset).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_ENTITY_MAP,
    DOMAIN,
    ENTITY_KEY_MAIN_METER_POWER,
    ENTITY_KEY_SPOT_ELECTRICITY_PRICE,
)
from ..devices import hub_device_info
from ..helpers.last_period_helper import LastPeriodMixin
from ..helpers.state_helper import read_float_state
from ..properties import hub_properties
from .savings_data import HourlyCounterState, read_counter_delta

LOGGER = logging.getLogger(__name__)

# PwM PV's "Energy import" (sensor.py, PwM_PV_INTEGRAL_SENSORS), found by
# its unique_id suffix -- never by entity_id. Issue #152: with the optional
# field Main meter power picked, PwM PV's "Main meter energy import"
# instead -- the inverter's own meter may sit behind e.g. a rental unit.
_SOURCE_KEY = "energy_import"
_MAIN_METER_SOURCE_KEY = "main_meter_energy_import"

_TOTAL_KEY = "grid_purchase_cost"

# Period -> its id format (strftime, local time); the id changes exactly
# when the period rolls over.
PURCHASE_COST_PERIODS: dict[str, str] = {
    "today": "%Y-%m-%d",
    "month": "%Y-%m",
    "year": "%Y",
}


def _period_key(period: str) -> str:
    return f"{_TOTAL_KEY}_{period}"


_PERIOD_NAMES = {"today": "today", "month": "this month", "year": "this year"}


def _cost_description(key: str, name: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        name=name,
        icon="mdi:cash-minus",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="DKK",
        suggested_display_precision=2,
    )


PwM_GRID_PURCHASE_COST_SENSOR = _cost_description(_TOTAL_KEY, "Grid purchase cost")
PwM_GRID_PURCHASE_COST_PERIOD_SENSORS: dict[str, SensorEntityDescription] = {
    period: _cost_description(_period_key(period), f"Grid purchase cost {_PERIOD_NAMES[period]}")
    for period in PURCHASE_COST_PERIODS
}


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


@dataclass
class PurchaseCostLedger:
    """total: DKK since installation (unrounded). counter: Energy import's
    last booked reading. periods: period -> (period id, total at its
    start). last_periods: period -> what the previous one ended at."""

    total: float = 0.0
    counter: HourlyCounterState = field(default_factory=HourlyCounterState)
    periods: dict[str, tuple[str, float]] = field(default_factory=dict)
    last_periods: dict[str, float] = field(default_factory=dict)


def book_purchase(
    ledger: PurchaseCostLedger,
    entity_id: str | None,
    raw_kwh: float | None,
    price: float | None,
) -> PurchaseCostLedger:
    """Adds Energy import's rise since the last booking x price. Without a
    price the reading is not taken, so the rise is booked once a price is
    back -- every kWh bought counts. Without a reading nothing changes."""
    if price is None or raw_kwh is None:
        return ledger
    delta, counter = read_counter_delta(ledger.counter, entity_id, raw_kwh)
    if delta is None:
        return ledger
    return PurchaseCostLedger(
        total=ledger.total + delta * price,
        counter=counter,
        periods=dict(ledger.periods),
        last_periods=dict(ledger.last_periods),
    )


def roll_periods(ledger: PurchaseCostLedger, now: datetime) -> PurchaseCostLedger:
    """Starts every period whose id differs from now's at the current
    total, so its value starts at 0 -- and keeps what the period that
    ended came to as its last_period."""
    periods = dict(ledger.periods)
    last_periods = dict(ledger.last_periods)
    for period, fmt in PURCHASE_COST_PERIODS.items():
        period_id = now.strftime(fmt)
        previous = periods.get(period)
        if previous is not None and previous[0] == period_id:
            continue
        if previous is not None:
            last_periods[period] = round(ledger.total - previous[1], 2) + 0.0
        periods[period] = (period_id, ledger.total)
    return PurchaseCostLedger(
        total=ledger.total, counter=ledger.counter, periods=periods, last_periods=last_periods
    )


def period_values(ledger: PurchaseCostLedger) -> dict[str, float]:
    """Period -> DKK since its start."""
    return {
        period: round(ledger.total - start_total, 2) + 0.0  # -0.0 -> 0.0
        for period, (_period_id, start_total) in ledger.periods.items()
    }


def period_start(period: str, period_id: str | None) -> datetime | None:
    """Local start of a period from its id -- the period sensors' last_reset."""
    if not period_id:
        return None
    try:
        start = datetime.strptime(period_id, PURCHASE_COST_PERIODS[period])
    except (KeyError, ValueError):
        return None
    return start.replace(tzinfo=dt_util.get_default_time_zone())


@dataclass
class PurchaseCostStoredData(ExtraStoredData):
    ledger: PurchaseCostLedger

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.ledger.total,
            "counter_entity_id": self.ledger.counter.last_entity_id,
            "counter_raw_value": self.ledger.counter.last_raw_value,
            "periods": {
                period: [period_id, start_total]
                for period, (period_id, start_total) in self.ledger.periods.items()
            },
            "last_periods": dict(self.ledger.last_periods),
        }

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> "PurchaseCostStoredData":
        periods: dict[str, tuple[str, float]] = {}
        for period, value in (restored.get("periods") or {}).items():
            if period in PURCHASE_COST_PERIODS and isinstance(value, list) and len(value) == 2:
                try:
                    periods[period] = (str(value[0]), float(value[1]))
                except (TypeError, ValueError):
                    continue
        last_periods: dict[str, float] = {}
        for period, value in (restored.get("last_periods") or {}).items():
            if period in PURCHASE_COST_PERIODS:
                try:
                    last_periods[period] = float(value)
                except (TypeError, ValueError):
                    continue
        raw = restored.get("counter_raw_value")
        return cls(
            PurchaseCostLedger(
                total=float(restored.get("total") or 0.0),
                counter=HourlyCounterState(
                    last_entity_id=restored.get("counter_entity_id"),
                    last_raw_value=float(raw) if raw is not None else None,
                ),
                periods=periods,
                last_periods=last_periods,
            )
        )


# ---------------------------------------------------------------------------
# Entities
# ---------------------------------------------------------------------------


class PwMngtGridPurchaseCostPeriodSensor(LastPeriodMixin, RestoreEntity, SensorEntity):
    """One period (today / this month / this year). Its value is pushed by
    PwMngtGridPurchaseCostSensor; until then the restored value stands, so
    a restart never shows a dip to 0 that statistics would read as a
    negative cost."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, period: str) -> None:
        self.entity_description = PwM_GRID_PURCHASE_COST_PERIOD_SENSORS[period]
        self._attr_unique_id = f"{entry.entry_id}_{self.entity_description.key}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = None
        self._attr_last_reset = None
        self.period = period
        self._pushed = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not self._pushed:
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._attr_native_value = read_float_state(last_state)
                last_reset = last_state.attributes.get("last_reset")
                self._attr_last_reset = dt_util.parse_datetime(last_reset) if last_reset else None
        self._async_init_last_period(await self.async_get_last_state(), self.period)
        self.async_write_ha_state()

    @callback
    def set_value(self, value: float, period_id: str | None, last_period: float | None) -> None:
        self._pushed = True
        if last_period is not None:
            self._set_last_period(last_period)
        self._attr_native_value = value
        self._attr_last_reset = period_start(self.period, period_id)
        if self.hass is not None:
            self.async_write_ha_state()


class PwMngtGridPurchaseCostSensor(RestoreEntity, SensorEntity):
    """The running total -- owns the ledger and pushes the period values."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: ConfigEntry,
        period_sensors: list[PwMngtGridPurchaseCostPeriodSensor],
    ) -> None:
        self.entity_description = PwM_GRID_PURCHASE_COST_SENSOR
        self._attr_unique_id = f"{entry.entry_id}_{_TOTAL_KEY}"
        self._attr_device_info = hub_device_info(entry)
        self._attr_native_value = None
        self._entry = entry
        self._period_sensors = period_sensors
        self._ledger = PurchaseCostLedger()
        self._source_entity_id: str | None = None
        # The price in force since the last booking -- see module docstring.
        self._price: float | None = None

    @property
    def extra_restore_state_data(self) -> PurchaseCostStoredData:
        return PurchaseCostStoredData(self._ledger)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        restored = await self.async_get_last_extra_data()
        if restored is not None:
            self._ledger = PurchaseCostStoredData.from_dict(restored.as_dict()).ledger
            self._attr_native_value = round(self._ledger.total, 2)
        self._price = hub_properties.electricity_price(self.hass, self._entry)

        price_entity_id = self._entry.options.get(CONF_ENTITY_MAP, {}).get(
            ENTITY_KEY_SPOT_ELECTRICITY_PRICE
        )
        if price_entity_id:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [price_entity_id], self._handle_price_change
                )
            )
        # Midnight: book the last minutes of the day, then roll the periods,
        # also when nothing is bought (e.g. while selling).
        self.async_on_remove(
            async_track_time_change(self.hass, self._handle_midnight, hour=0, minute=0, second=0)
        )

        if not self._start_source_tracking():
            # First-ever setup: Energy import is added in the same batch
            # and may not be in the entity registry yet -- retry once,
            # as the integration sensors in sensor.py do.
            @callback
            def _retry(_now) -> None:
                if not self._start_source_tracking():
                    LOGGER.warning(
                        "Could not find PwM PV's Energy import sensor for %s; "
                        "it will not count anything",
                        self.entity_id,
                    )
                    self._publish()

            self.async_on_remove(async_call_later(self.hass, 2, _retry))

    def _start_source_tracking(self) -> bool:
        # A switch of source re-anchors the counter (read_counter_delta: a
        # new entity_id books 0 and becomes the baseline) -- no jump.
        source_key = (
            _MAIN_METER_SOURCE_KEY
            if self._entry.options.get(CONF_ENTITY_MAP, {}).get(ENTITY_KEY_MAIN_METER_POWER)
            else _SOURCE_KEY
        )
        source_entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self._entry.entry_id}_pv_{source_key}"
        )
        if not source_entity_id:
            return False
        self._source_entity_id = source_entity_id
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [source_entity_id], self._handle_source_change
            )
        )
        self._book()
        return True

    @callback
    def _handle_source_change(self, _event: Event) -> None:
        self._book()

    @callback
    def _handle_price_change(self, _event: Event) -> None:
        # The rise so far happened at the old price.
        self._book()
        self._price = hub_properties.electricity_price(self.hass, self._entry)

    @callback
    def _handle_midnight(self, _now: datetime) -> None:
        self._book()

    @callback
    def _book(self) -> None:
        raw_kwh = (
            read_float_state(self.hass.states.get(self._source_entity_id))
            if self._source_entity_id
            else None
        )
        if self._price is None:
            # Strømligning was unavailable -- try again, so the rise gets
            # booked as soon as there is a price.
            self._price = hub_properties.electricity_price(self.hass, self._entry)
        ledger = book_purchase(self._ledger, self._source_entity_id, raw_kwh, self._price)
        self._ledger = roll_periods(ledger, dt_util.now())
        self._publish()

    @callback
    def _publish(self) -> None:
        self._attr_native_value = round(self._ledger.total, 2)
        values = period_values(self._ledger)
        for sensor in self._period_sensors:
            if sensor.period in values:
                sensor.set_value(
                    values[sensor.period],
                    self._ledger.periods[sensor.period][0],
                    self._ledger.last_periods.get(sensor.period),
                )
        self.async_write_ha_state()


def grid_purchase_cost_entities(entry: ConfigEntry) -> list[SensorEntity]:
    """The four sensors, the total first."""
    periods = [PwMngtGridPurchaseCostPeriodSensor(entry, period) for period in PURCHASE_COST_PERIODS]
    return [PwMngtGridPurchaseCostSensor(entry, periods), *periods]
