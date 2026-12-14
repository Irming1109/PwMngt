"""Issue #187 -- no Node-RED counterpart: the tenants' expected use per
weekday and hour, from the hourly long-term statistics of PwM PV's
"Tenants energy" counter (sensor.py, the main meter minus the inverter's
own grid meter).

Tenants use power at fixed times (Claus 2026-12-10: Monday morning,
Wednesday and Sunday afternoon), so one average for all days would hit
wrong. Each weekday x hour gets the median of the same weekday and hour
over the last _PROFILE_WEEKS weeks -- the median, so one holiday or a
week away doesn't skew it once there are three. A weekday is used from
its first whole measured day (Claus 2026-12-14: a measured Monday beats
an average of other days -- the Mondays are about twice the other days'
daytime use); a weekday not measured yet uses that hour's average over
all measured days. Before the first whole day the profile isn't used
(None) and the plan uses a preliminary day (calculate_preliminary(), issue #187,
Claus 2026-12-10): each hour's mean of the hours measured so far, the
mean of all of them for an hour not measured yet -- once at least
_MIN_PRELIMINARY_HOURS are measured. The profile starts from nothing --
no seed (Claus 2026-12-10).

Level factor (issue #190, Claus 2026-12-14): the median over weeks lags
behind a rise (the heat pump in a cold spell), so today's and tomorrow's
expected hours are multiplied by the last LEVEL_DAYS whole days' measured
kWh over what the profile expects for those same days, within
LEVEL_FACTOR_RANGE -- as the house's averages (consumption_data.py). With
one week measured the profile is those days, so the factor is 1.

Long-term statistics rather than state history: they are never purged
(see helpers/statistics_helper.py).

    Node-RED sensor                          PwMngt
    (none -- sensor.forbrug_andre_forbrugere  sensor tenants_consumption_profile (PwM PV)
     and sensor.forbrug_museum measure the
     same tenants, but are not ported)
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import event
from homeassistant.util import dt as dt_util

from ..devices import pv_device_info
from ..helpers.statistics_helper import fetch_hourly_sums
from ..properties import pv_properties
from .consumption_data import LEVEL_DAYS, LEVEL_FACTOR_RANGE

LOGGER = logging.getLogger(__name__)

_PROFILE_WEEKS = 6
_MIN_WEEKS = 1
_MIN_DAYS = 1
# Issue #187: the preliminary day needs this many measured hours.
_MIN_PRELIMINARY_HOURS = 3
# An hour above this is a counter glitch, not tenants (a main fuse of
# 3 x 63 A is about 43 kW).
_MAX_HOURLY_KWH = 50.0
# Startup: give the recorder time to come up before the first read.
_STARTUP_DELAY_SECONDS = 60
# Each hour's statistics row is compiled a few minutes after the hour.
_REFRESH_MINUTE = 15

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass
class TenantsProfile:
    """The result of calculate_tenants_profile(). slots[weekday][hour] is
    the median kWh (None while that weekday isn't measured), hour_average[hour] the
    mean over all measured days."""

    days_measured: int = 0
    slots: list[list[float | None]] = field(
        default_factory=lambda: [[None] * 24 for _ in WEEKDAYS]
    )
    weeks: list[list[int]] = field(default_factory=lambda: [[0] * 24 for _ in WEEKDAYS])
    hour_average: list[float | None] = field(default_factory=lambda: [None] * 24)
    # Issue #190: what expected_day() multiplies by.
    level_factor: float = 1.0

    def expected_kwh(self, weekday: int, hour: int) -> float | None:
        """The tenants' expected kWh in that local weekday (0 = Monday) and
        hour, or None while too little is measured."""
        if self.days_measured < _MIN_DAYS:
            return None
        slot = self.slots[weekday][hour]
        return slot if slot is not None else self.hour_average[hour]

    def expected_day(self, day: date) -> list[float] | None:
        """The 24 hours of that local day, or None while too little is
        measured."""
        hours = [self.expected_kwh(day.weekday(), hour) for hour in range(24)]
        if any(value is None for value in hours):
            return None
        return [round(value * self.level_factor, 3) for value in hours]


def hourly_kwh(sums: dict[int, float]) -> dict[datetime, float]:
    """Each hour's kWh, keyed by the hour's local start, from a counter's
    cumulative value at each hour's end. Negative hours (the signed
    counter, see sensor.py's PwM_PV_TENANTS_POWER_SENSOR) count as 0; a gap
    in the series or an implausible hour is left out."""
    result: dict[datetime, float] = {}
    ends = sorted(sums)
    for previous_end, end in zip(ends, ends[1:]):
        if end - previous_end != 3600:
            continue
        kwh = sums[end] - sums[previous_end]
        if kwh > _MAX_HOURLY_KWH:
            continue
        start = dt_util.as_local(dt_util.utc_from_timestamp(previous_end))
        result[start] = max(0.0, kwh)
    return result


def calculate_tenants_profile(hours: dict[datetime, float]) -> TenantsProfile:
    """The profile from each measured hour's kWh, keyed by the hour's
    local start. Only whole days (24 measured hours) count."""
    by_day: dict[date, dict[int, float]] = {}
    for start, kwh in hours.items():
        by_day.setdefault(start.date(), {})[start.hour] = kwh
    days = {day: values for day, values in by_day.items() if len(values) >= 24}

    profile = TenantsProfile(days_measured=len(days))
    samples = [[[] for _ in range(24)] for _ in WEEKDAYS]
    all_days: list[list[float]] = [[] for _ in range(24)]
    for day, values in days.items():
        for hour in range(24):
            samples[day.weekday()][hour].append(values[hour])
            all_days[hour].append(values[hour])
    for weekday in range(len(WEEKDAYS)):
        for hour in range(24):
            values = samples[weekday][hour]
            profile.weeks[weekday][hour] = len(values)
            if len(values) >= _MIN_WEEKS:
                profile.slots[weekday][hour] = round(statistics.median(values), 3)
    for hour in range(24):
        if all_days[hour]:
            profile.hour_average[hour] = round(statistics.fmean(all_days[hour]), 3)
    profile.level_factor = tenants_level_factor(profile, days)
    return profile


def tenants_level_factor(profile: TenantsProfile, days: dict[date, dict[int, float]]) -> float:
    """Issue #190: the last LEVEL_DAYS whole days' measured kWh over what
    the profile (before the factor) expects for them, within
    LEVEL_FACTOR_RANGE -- 1.0 with fewer than two of them."""
    recent = sorted(days)[-LEVEL_DAYS:]
    if len(recent) < 2:
        return 1.0
    measured = sum(sum(days[day].values()) for day in recent)
    expected = 0.0
    for day in recent:
        for hour in range(24):
            value = profile.expected_kwh(day.weekday(), hour)
            if value is None:
                return 1.0
            expected += value
    if expected <= 0:
        return 1.0
    low, high = LEVEL_FACTOR_RANGE
    return round(min(max(measured / expected, low), high), 2)


def calculate_preliminary(hours: dict[datetime, float]) -> list[float] | None:
    """Issue #187: the tenants' kWh for each hour 00-23 from what is
    measured so far, partial days included -- each hour's mean, the mean
    of all measured hours for an hour not measured yet. None below
    _MIN_PRELIMINARY_HOURS measured hours."""
    if len(hours) < _MIN_PRELIMINARY_HOURS:
        return None
    by_hour: list[list[float]] = [[] for _ in range(24)]
    for start, kwh in hours.items():
        by_hour[start.hour].append(kwh)
    overall = statistics.fmean(hours.values())
    return [
        round(statistics.fmean(values) if values else overall, 3) for values in by_hour
    ]


class PwMngtTenantsProfileSensor(SensorEntity):
    """Diagnostic sensor on PwM PV: state = days measured, attributes =
    today's and tomorrow's expected hours plus the whole profile. The
    profile attributes are not recorded (168 numbers every hour)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description = SensorEntityDescription(
        key="tenants_consumption_profile",
        name="Tenants consumption profile",
        icon="mdi:home-group",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="d",
    )
    _unrecorded_attributes = frozenset({"profile", "weeks", "hour_average"})

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_pv_{self.entity_description.key}"
        self._attr_device_info = pv_device_info(entry)
        self._attr_native_value = None
        self._profile = TenantsProfile()
        self._preliminary: list[float] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            event.async_track_time_change(
                self.hass, self._handle_refresh, minute=_REFRESH_MINUTE, second=0
            )
        )
        self.async_on_remove(
            event.async_call_later(self.hass, _STARTUP_DELAY_SECONDS, self._handle_refresh)
        )

    @callback
    def _handle_refresh(self, _now=None) -> None:
        self.hass.async_create_task(self._async_refresh())

    async def _async_refresh(self) -> None:
        entity_id = pv_properties.tenants_energy_entity_id(self.hass, self._entry)
        if not entity_id:
            return
        end = dt_util.now().replace(minute=0, second=0, microsecond=0)
        start = (end - timedelta(weeks=_PROFILE_WEEKS)).replace(hour=0)
        try:
            sums = await fetch_hourly_sums(self.hass, [entity_id], start, end)
        except Exception:  # noqa: BLE001 -- never let the profile break setup
            LOGGER.exception("PwMngt: could not read the statistics of %s", entity_id)
            return
        hours = hourly_kwh(sums.get(entity_id) or {})
        self._profile = calculate_tenants_profile(hours)
        self._preliminary = calculate_preliminary(hours)
        self._attr_native_value = self._profile.days_measured
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict:
        today = dt_util.now().date()
        profile = self._profile
        return {
            "expected_today": profile.expected_day(today),
            "expected_tomorrow": profile.expected_day(today + timedelta(days=1)),
            # Issue #187: the plan's day while the profile is too thin.
            "expected_preliminary": self._preliminary,
            "profile": dict(zip(WEEKDAYS, profile.slots)),
            "weeks": dict(zip(WEEKDAYS, profile.weeks)),
            "hour_average": profile.hour_average,
            "level_factor": profile.level_factor,
        }
