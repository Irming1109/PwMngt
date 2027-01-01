"""Issue #242 -- no Node-RED counterpart: which "PV battery price difference"
suits this installation, calculated from its own last _PERIOD_DAYS days.

The price difference decides how much dearer an hour must be than the charge
price before the night charge covers it. Too high and savings are lost, too
low and more power goes through the battery for next to nothing.

Once a day the days are replayed hour by hour with every option of the
select: calculate_battery_charge_decision() itself plans each night (so its
rules live in one place), and the battery's SoC, the grid's kWh and the cost
follow from the measured prices, house and PV. Simplified on purpose:
- The measured PV stands in for the forecast.
- A sale from the battery isn't counted.
- The tenants are part of the use only while the battery covers them.

What is advised: each option's savings less _WEAR_PRICE for every kWh through
the battery. All options within _GOOD_MARGIN kr a month of the best are
"good", and the highest of them is advised, as it wears the battery the
least. The best option alone is no advice: on a small battery the curve is so
flat that it jumped between 0.30 and 1.00 on the same installation (Claus
2027-01-01). A current value among the good ones is left as it is.

PwMngt never changes the setting itself. The battery card's message is
ignored with the action pwmngt.ignore_price_difference_advice -- until the
user picks another price difference.

Long-term statistics rather than state history: they are never purged (see
helpers/statistics_helper.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import fmean, median
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import event, restore_state
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from ..const import DOMAIN, PRICE_DIFFERENCE_OPTIONS
from ..devices import pv_device_info
from ..helpers.state_helper import read_float_state
from ..helpers.statistics_helper import fetch_hourly_means, fetch_hourly_sums
from ..properties import charger_properties, hub_properties, pv_properties
from .battery_charge_decision import (
    BILLING_METHOD_FIXED_PRICE,
    BatteryChargeInputs,
    calculate_battery_charge_decision,
    charge_room_pct,
    effective_max_charge,
)

LOGGER = logging.getLogger(__name__)

_PERIOD_DAYS = 45
# The first days only feed the house's averages, as the plan reads them.
_LEAD_IN_DAYS = 3
_AVERAGE_DAYS = 14
MIN_DAYS = 30
# kr a kWh through the battery must give to be worth the wear.
_WEAR_PRICE = 0.20
# kr a month: options this close to the best are equally good.
_GOOD_MARGIN = 5.0
_DAYS_PER_MONTH = 30

# A day with more missing house hours than this is left out.
_MAX_MISSING_HOURS = 2
# An hour above this many times the hour's median plus 1 kWh is a car charge
# the charger's counter didn't take off in the same hour (an Easee reports
# its energy in steps).
_MAX_TIMES_MEDIAN = 3.0

# Measured losses: what the battery's round trip costs (grid kWh per house
# kWh), its range, and the value until enough is measured.
_DEFAULT_ROUND_TRIP = 1.15
_ROUND_TRIP_RANGE = (1.05, 1.35)
_MIN_LOSS_HOURS = 10
_PV_CHARGE_LOSS = 1.05
# Sale price for a PV surplus over the purchase price, while Strømligning's
# sale price has no statistics.
_SALE_PRICE_SHARE = 0.4

_DAILY_RUN = {"hour": 0, "minute": 40, "second": 0}
_STARTUP_DELAY_SECONDS = 120

STATUS_COLLECTING = "collecting"  # Fewer than MIN_DAYS days measured.
STATUS_OK = "ok"  # The current value is among the good ones.
STATUS_CHANGE = "change"  # Another value is advised.
STATUS_NOT_AVAILABLE = "not_available"  # No battery size, or a fixed price.


def signal_ignore_price_advice(entry_id: str) -> str:
    """Dispatcher signal from services.py: hide the battery card's message."""
    return f"{DOMAIN}_{entry_id}_ignore_price_difference_advice"


@dataclass(frozen=True)
class AdviceDay:
    """One measured day, 24 hours each: purchase price and sale price
    (kr/kWh), the house without the cars and the PV production (kWh)."""

    prices: list[float]
    sale_prices: list[float]
    house: list[float]
    pv: list[float]


@dataclass(frozen=True)
class Plant:
    """What the replay needs to know about the installation."""

    battery_size: float
    min_soc: float
    max_charge_w: float | None
    nightly_target: float
    battery_factor: float
    always_charge_price: float
    billing_method: str
    round_trip: float


@dataclass(frozen=True)
class LossHour:
    """One hour's kWh for measure_round_trip()."""

    house: float
    grid: float  # bought less sold
    charged: float
    discharged: float
    pv: float


def measure_round_trip(
    hours: list[LossHour], soc_change_pct: float, battery_size: float
) -> float:
    """Grid kWh per kWh the house gets through the battery: the inverter's
    loss while charging times its loss while discharging (hours without PV)
    times the battery's own (all charged less all discharged)."""
    dark = [hour for hour in hours if hour.pv < 0.02]
    charge = [h for h in dark if h.charged > 0.5 and h.discharged < 0.05]
    discharge = [h for h in dark if h.discharged > 0.2 and h.charged < 0.02]
    total_out = sum(hour.discharged for hour in hours)
    if min(len(charge), len(discharge)) < _MIN_LOSS_HOURS or total_out < battery_size:
        return _DEFAULT_ROUND_TRIP
    to_house = sum(hour.house - hour.grid for hour in discharge)
    if to_house <= 0:
        return _DEFAULT_ROUND_TRIP
    charging = sum(h.grid - h.house for h in charge) / sum(h.charged for h in charge)
    discharging = sum(hour.discharged for hour in discharge) / to_house
    stored = soc_change_pct / 100 * battery_size
    internal = (sum(hour.charged for hour in hours) - stored) / total_out
    low, high = _ROUND_TRIP_RANGE
    return round(min(max(charging * discharging * internal, low), high), 3)


def without_outliers(house: list[list[float | None]]) -> list[list[float] | None]:
    """Each day's 24 house hours with the missing ones filled by the hour's
    average and the outliers (see _MAX_TIMES_MEDIAN) cut -- None for a day
    missing more than _MAX_MISSING_HOURS."""
    by_hour = [[day[hour] for day in house if day[hour] is not None] for hour in range(24)]
    if not all(by_hour):
        return [None] * len(house)
    highest = [_MAX_TIMES_MEDIAN * median(values) + 1.0 for values in by_hour]
    average = [
        fmean(min(value, highest[hour]) for value in values)
        for hour, values in enumerate(by_hour)
    ]
    result: list[list[float] | None] = []
    for day in house:
        if sum(value is None for value in day) > _MAX_MISSING_HOURS:
            result.append(None)
            continue
        result.append(
            [
                average[hour] if value is None else min(value, highest[hour])
                for hour, value in enumerate(day)
            ]
        )
    return result


def _night_inputs(
    day: AdviceDay, average: list[float], plant: Plant, price_difference: float, soc_pct: float
) -> BatteryChargeInputs:
    """What Battery charge status would have planned the day's night with."""
    night = sum(average[17:]) + sum(average[:6])
    evening = sum(average[17:21])
    return BatteryChargeInputs(
        prices_tomorrow=[round(price, 2) for price in day.prices],
        battery_max_charge_raw=plant.max_charge_w,
        billing_method=plant.billing_method,
        expected_solar_tomorrow_8_16=sum(day.pv[8:16]),
        day_consumption=sum(average[8:16]),
        battery_size=plant.battery_size,
        battery_target=plant.nightly_target,
        price_difference_threshold=price_difference,
        previous_status="not_calculated",
        battery_min_soc=plant.min_soc,
        night_consumption=night,
        night_consumption_raw=night,
        evening_consumption=evening,
        evening_consumption_adjusted=evening,
        late_evening_consumption=sum(average[21:]),
        day_hourly_consumption=average[6:17],
        pv_hourly_tomorrow=day.pv[6:17],
        pv_forecast_17_21_tomorrow=sum(day.pv[17:21]),
        battery_factor=plant.battery_factor,
        always_charge_price=plant.always_charge_price,
        start_soc=soc_pct,
    )


def replay(days: list[AdviceDay], plant: Plant, price_difference: float) -> tuple[float, float]:
    """(cost in kr, kWh the house got from the battery) over the days after
    _LEAD_IN_DAYS with this price difference."""
    size, factor = plant.battery_size, plant.battery_factor
    lowest = plant.min_soc / 100 * size
    grid_per_soc = plant.round_trip / factor  # grid kWh per kWh of SoC
    charge_per_hour = (
        charge_room_pct(1, size, effective_max_charge(plant.max_charge_w)) / 100 * size
    )
    soc = lowest
    cost = used = charge_price = 0.0
    for index in range(_LEAD_IN_DAYS, len(days)):
        day = days[index]
        past = days[max(0, index - _AVERAGE_DAYS) : index]
        average = [fmean(other.house[hour] for other in past) for hour in range(24)]
        status, plan = calculate_battery_charge_decision(
            _night_inputs(day, average, plant, price_difference, soc / size * 100)
        )
        planned = status == "yes_tomorrow"

        # The night's charge, cheapest hours first.
        charges: dict[int, float] = {}
        floors: dict[int, float] = {}
        if planned:
            missing = (plan.get("charge_target") or 0) / 100 * size - soc
            hours = [hour for hour in range(17) if plan.get(f"hour_{hour}")]
            for hour in sorted(hours, key=lambda hour: day.prices[hour]):
                if missing <= 0:
                    break
                charges[hour] = min(missing, charge_per_hour)
                missing -= charges[hour]
            floors = {
                hour: floor / 100 * size
                for hour, floor in zip(plan.get("day_hours") or [], plan.get("day_floors") or [])
            }
        charge_price = (
            sum(day.prices[hour] * kwh for hour, kwh in charges.items()) / sum(charges.values())
            if charges
            else fmean(sorted(day.prices[:6])[:4])
        )

        released: set[int] = set()
        evening_reserve = lowest
        for hour in range(24):
            if hour == 6:
                # battery_data's plan_pv_release(): what the evening doesn't
                # need covers the day's dearest hours.
                evening_reserve = (
                    lowest + (sum(average[17:]) + sum(average[17:21]) / 4) * factor
                )
                spare = soc - evening_reserve - sum(
                    max(average[h] - day.pv[h], 0.0) * factor for h in floors
                )
                others = [h for h in range(6, 17) if h not in floors]
                for other in sorted(others, key=lambda h: -day.prices[h]):
                    if spare <= 0 or day.prices[other] <= charge_price * plant.round_trip:
                        break
                    released.add(other)
                    spare -= max(average[other] - day.pv[other], 0.0) * factor

            net = day.house[hour] - day.pv[hour]
            grid = net
            if hour in charges:
                soc += charges[hour]
                grid += charges[hour] * grid_per_soc
            elif net < 0:
                stored = min(-net / _PV_CHARGE_LOSS, size - soc)
                soc += stored
                grid = net + stored * _PV_CHARGE_LOSS
            else:
                if hour < 6:
                    floor = None if planned else lowest
                elif hour < 17:
                    if hour in floors:
                        floor = floors[hour]
                    elif hour in released:
                        floor = evening_reserve
                    else:
                        floor = None if planned else lowest
                else:
                    free = hour < 21 or day.prices[hour] > charge_price
                    floor = lowest if free else None
                if floor is not None:
                    taken = min(net * factor, max(soc - floor, 0.0))
                    soc -= taken
                    used += taken / factor
                    grid = net - taken / factor
            cost += grid * (day.prices[hour] if grid > 0 else day.sale_prices[hour])
    # What is left in the battery is worth what it costs to charge it.
    return cost - (soc - lowest) * grid_per_soc * charge_price, used


def calculate_advice_table(
    days: list[AdviceDay], plant: Plant, options: list[float]
) -> list[dict[str, float]]:
    """Every option with what it gives a month: kr saved against the highest
    option, kWh through the battery and full cycles."""
    months = (len(days) - _LEAD_IN_DAYS) / _DAYS_PER_MONTH
    results = {option: replay(days, plant, option) for option in options}
    highest_cost = results[max(options)][0]
    return [
        {
            "value": option,
            "saved": round((highest_cost - cost) / months, 1),
            "kwh": round(used / months, 1),
            "cycles": round(used * plant.battery_factor / plant.battery_size / months, 2),
        }
        for option, (cost, used) in sorted(results.items())
    ]


def advise(table: list[dict[str, float]], current: float) -> dict[str, Any] | None:
    """The advice for the current price difference: whether it is among the
    good ones, the advised value, and what that gives a month against the
    current one. None without a table."""
    if not table:
        return None

    def worth(row: dict[str, float]) -> float:
        return row["saved"] - _WEAR_PRICE * row["kwh"]

    best = max(worth(row) for row in table)
    good = [row for row in table if worth(row) >= best - _GOOD_MARGIN]
    now = min(table, key=lambda row: abs(row["value"] - current))
    advised = now if now in good else max(good, key=lambda row: row["value"])
    return {
        "status": STATUS_OK if advised is now else STATUS_CHANGE,
        "recommended": advised["value"],
        "good_from": min(row["value"] for row in good),
        "good_to": max(row["value"] for row in good),
        "extra_saved_month": round(advised["saved"] - now["saved"], 1),
        "extra_kwh_month": round(advised["kwh"] - now["kwh"], 1),
        "extra_cycles_month": round(advised["cycles"] - now["cycles"], 2),
    }


def hourly_changes(sums: dict[int, float] | None) -> dict[int, float]:
    """A counter's rise (kWh) in each hour, keyed by the hour's end."""
    values = sums or {}
    return {
        end: max(value - values[end - 3600], 0.0)
        for end, value in values.items()
        if end - 3600 in values
    }


@dataclass
class PriceAdviceStoredData(restore_state.ExtraStoredData):
    """What survives a restart: the last calculated table, and the price
    difference the user has ignored the message for."""

    table: list[dict[str, float]]
    days: int
    calculated: str | None
    ignored_for: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "days": self.days,
            "calculated": self.calculated,
            "ignored_for": self.ignored_for,
        }


class PwMngtPriceDifferenceAdviceSensor(restore_state.RestoreEntity, SensorEntity):
    """Diagnostic sensor on PwM PV: state = the advised price difference
    (the current one when that is fine), None while too little is measured."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description = SensorEntityDescription(
        key="price_difference_advice",
        name="Recommended price difference",
        icon="mdi:lightbulb-on-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="kr/kWh",
        suggested_display_precision=2,
    )
    _unrecorded_attributes = frozenset({"table"})

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_pv_{self.entity_description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._table: list[dict[str, float]] = []
        self._days = 0
        self._calculated: str | None = None
        self._ignored_for: float | None = None
        self._tracking = False
        self._running = False

    @property
    def extra_restore_state_data(self) -> PriceAdviceStoredData:
        return PriceAdviceStoredData(
            self._table, self._days, self._calculated, self._ignored_for
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        restored = await self.async_get_last_extra_data()
        if restored is not None:
            data = restored.as_dict()
            self._table = list(data.get("table") or [])
            self._days = int(data.get("days") or 0)
            self._calculated = data.get("calculated")
            self._ignored_for = data.get("ignored_for")
        self._track_setting()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_ignore_price_advice(self._entry.entry_id), self._handle_ignore
            )
        )
        self.async_on_remove(
            event.async_track_time_change(self.hass, self._handle_run, **_DAILY_RUN)
        )
        self.async_on_remove(
            event.async_call_later(self.hass, _STARTUP_DELAY_SECONDS, self._handle_startup)
        )

    def _track_setting(self) -> None:
        """Follow the select -- on a new installation it is only in the
        registry once the select platform is set up."""
        entity_id = pv_properties.battery_price_difference_entity_id(self.hass, self._entry)
        if self._tracking or not entity_id:
            return
        self._tracking = True
        self.async_on_remove(
            event.async_track_state_change_event(
                self.hass, [entity_id], self._handle_setting_changed
            )
        )

    def _current(self) -> float | None:
        entity_id = pv_properties.battery_price_difference_entity_id(self.hass, self._entry)
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    @callback
    def _handle_setting_changed(self, _event) -> None:
        """The advice is compared with the new value at once. Another value
        than the ignored one ends the ignoring -- for good, so going back to
        the old value shows the message again."""
        current = self._current()
        if current is None:
            return
        if self._ignored_for is not None and current != self._ignored_for:
            self._ignored_for = None
        self.async_write_ha_state()

    @callback
    def _handle_ignore(self) -> None:
        self._ignored_for = self._current()
        self.async_write_ha_state()

    @callback
    def _handle_startup(self, _now=None) -> None:
        self._track_setting()
        if self._calculated == dt_util.now().date().isoformat():
            self.async_write_ha_state()
            return
        self._handle_run()

    @callback
    def _handle_run(self, _now=None) -> None:
        self.hass.async_create_task(self._async_run())

    async def _async_run(self) -> None:
        if self._running:
            return
        self._running = True
        try:
            await self._async_calculate()
        except Exception:  # noqa: BLE001 -- advice only, never in the way of the rest
            LOGGER.exception("PwMngt: could not calculate the recommended price difference")
        finally:
            self._running = False
        self.async_write_ha_state()

    def _number(self, entity_id: str | None) -> float | None:
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _billing_method(self) -> str:
        entity_id = hub_properties.billing_method_entity_id(self.hass, self._entry)
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state is not None else ""

    def _available_here(self) -> bool:
        """An advice needs a battery and prices that vary."""
        size = self._number(pv_properties.battery_size_entity_id(self.hass, self._entry))
        return bool(size) and self._billing_method() != BILLING_METHOD_FIXED_PRICE

    async def _async_calculate(self) -> None:
        hass, entry = self.hass, self._entry
        if not self._available_here():
            return
        size = self._number(pv_properties.battery_size_entity_id(hass, entry)) or 0.0
        target = self._number(pv_properties.battery_nightly_target_entity_id(hass, entry))
        if target is None:
            return  # Not calculated yet after a restart -- tomorrow's run has it.

        price_id = hub_properties.electricity_price_entity_id(hass, entry)
        sale_id = hub_properties.sale_price_entity_id(hass, entry)
        house_id = pv_properties.house_power_entity_id(hass, entry)
        soc_id = pv_properties.battery_soc_entity_id(hass, entry)
        counters = {
            key: pv_properties.energy_counter_entity_id(hass, entry, key)
            for key in (
                "pv_production",
                "energy_import",
                "energy_export",
                "battery_energy_charged",
                "battery_energy_discharged",
            )
        }
        if not (price_id and house_id and counters["pv_production"]):
            return
        charger_ids = charger_properties.consumption_source_entity_ids(hass, entry)
        tenants_id = (
            pv_properties.tenants_energy_entity_id(hass, entry)
            if pv_properties.tenants_cover_on(hass, entry)
            else None
        )

        midnight = dt_util.now().replace(hour=0, minute=0, second=0, microsecond=0)
        first = midnight - timedelta(days=_PERIOD_DAYS)
        means = await fetch_hourly_means(
            hass, [i for i in (price_id, sale_id, house_id, soc_id) if i], first, midnight
        )
        sums = await fetch_hourly_sums(
            hass,
            [i for i in (*counters.values(), *charger_ids, tenants_id) if i],
            first - timedelta(hours=1),
            midnight,
        )
        prices, sale_prices = means.get(price_id, {}), means.get(sale_id, {})
        house_w = means.get(house_id, {})
        flow = {key: hourly_changes(sums.get(i)) for key, i in counters.items()}
        cars = [hourly_changes(sums.get(i)) for i in charger_ids]
        tenants = hourly_changes(sums.get(tenants_id)) if tenants_id else {}
        tenants_average = self._hour_averages(tenants)

        # Each local day's 24 hours (a day the clocks change has 23 or 25
        # and is left out).
        raw: list[tuple[list[int], list[float | None]]] = []
        for offset in range(_PERIOD_DAYS):
            start = first + timedelta(days=offset)
            ends = [
                int((start + timedelta(hours=hour + 1)).timestamp()) for hour in range(24)
            ]
            if int((start + timedelta(days=1)).timestamp()) - int(start.timestamp()) != 86400:
                continue
            if any(end not in prices for end in ends):
                continue
            house: list[float | None] = []
            for end in ends:
                watts = house_w.get(end)
                car = sum(charger.get(end, 0.0) for charger in cars)
                house.append(None if watts is None else max(watts / 1000 - car, 0.0))
            raw.append((ends, house))

        days: list[AdviceDay] = []
        for (ends, _house), cleaned in zip(raw, without_outliers([h for _ends, h in raw])):
            if cleaned is None:
                continue
            if tenants_id:
                cleaned = [
                    use + tenants.get(end, tenants_average[hour])
                    for hour, (end, use) in enumerate(zip(ends, cleaned))
                ]
            days.append(
                AdviceDay(
                    prices=[prices[end] for end in ends],
                    sale_prices=[
                        sale_prices.get(end, prices[end] * _SALE_PRICE_SHARE) for end in ends
                    ],
                    house=cleaned,
                    pv=[flow["pv_production"].get(end, 0.0) for end in ends],
                )
            )
        self._days = max(len(days) - _LEAD_IN_DAYS, 0)
        if self._days < MIN_DAYS:
            self._table = []
            return

        loss_hours = sorted(
            end for end in house_w if all(end in flow[key] for key in flow)
        )
        soc = means.get(soc_id, {})
        soc_ends = [soc[end] for end in loss_hours if end in soc]
        round_trip = measure_round_trip(
            [
                LossHour(
                    house=house_w[end] / 1000,
                    grid=flow["energy_import"][end] - flow["energy_export"][end],
                    charged=flow["battery_energy_charged"][end],
                    discharged=flow["battery_energy_discharged"][end],
                    pv=flow["pv_production"][end],
                )
                for end in loss_hours
            ],
            soc_ends[-1] - soc_ends[0] if soc_ends else 0.0,
            size,
        )
        plant = Plant(
            battery_size=size,
            min_soc=pv_properties.battery_min_soc(hass, entry),
            max_charge_w=self._number(
                pv_properties.battery_max_charge_effect_entity_id(hass, entry)
            ),
            nightly_target=target,
            battery_factor=pv_properties.battery_factor(hass, entry),
            always_charge_price=self._number(
                pv_properties.battery_always_charge_price_entity_id(hass, entry)
            )
            or 0.0,
            billing_method=self._billing_method(),
            round_trip=round_trip,
        )
        options = [float(option) for option in PRICE_DIFFERENCE_OPTIONS]
        self._table = await hass.async_add_executor_job(
            calculate_advice_table, days, plant, options
        )
        self._calculated = dt_util.now().date().isoformat()
        LOGGER.debug(
            "PwMngt: price difference replayed over %d days (round trip %s): %s",
            self._days,
            round_trip,
            self._table,
        )

    @staticmethod
    def _hour_averages(values: dict[int, float]) -> list[float]:
        """Each local hour's average of an hourly series, 0 without any."""
        by_hour: list[list[float]] = [[] for _ in range(24)]
        for end, value in values.items():
            start: datetime = dt_util.as_local(dt_util.utc_from_timestamp(end - 3600))
            by_hour[start.hour].append(value)
        return [fmean(hours) if hours else 0.0 for hours in by_hour]

    def _advice(self) -> dict[str, Any] | None:
        current = self._current()
        if current is None or not self._available_here():
            return None
        return advise(self._table, current)

    @property
    def native_value(self) -> float | None:
        advice = self._advice()
        return advice["recommended"] if advice else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        advice = self._advice()
        current = self._current()
        status = STATUS_COLLECTING if self._available_here() else STATUS_NOT_AVAILABLE
        return {
            "status": status,
            **(advice or {}),
            "current": current,
            "ignored": self._ignored_for is not None and self._ignored_for == current,
            "days": self._days,
            "days_needed": MIN_DAYS,
            "calculated": self._calculated,
            "table": self._table,
        }
