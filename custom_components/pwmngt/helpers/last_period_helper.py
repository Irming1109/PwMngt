"""The "last_period" attribute on PwMngt's today / this month / this year
sensors (issue #151) -- what the previous period ended at, as on Home
Assistant's own utility meters.

Each sensor sets the value itself when its period rolls over (it knows its
final total). Until then -- right after the update, or when no value was
restored -- it is filled from long-term statistics: the sensor's "sum" at
the end of the previous period minus its "sum" at the end of the one
before. "sum" rather than "state": Home Assistant keeps "sum" running
across a last_reset (state_class total) and across a daily counter's drop
to 0 (total_increasing), so the difference is exactly the period's total.

Kept out of the Recorder (_unrecorded_attributes) -- it changes once a
period and is shown live only.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from .statistics_helper import fetch_hourly_sums

LAST_PERIOD_ATTRIBUTE = "last_period"

_DECIMALS = 2


def current_period_start(period: str, now: datetime) -> datetime:
    """Local start of the period ("today", "month", "year") now is in."""
    local = dt_util.as_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "month":
        return local.replace(day=1)
    if period == "year":
        return local.replace(month=1, day=1)
    return local


def previous_period_start(period: str, start: datetime) -> datetime:
    """Local start of the period before the one starting at start."""
    if period == "month":
        return (start - timedelta(days=1)).replace(day=1)
    if period == "year":
        return start.replace(year=start.year - 1)
    # A day back by calendar, not 24 h -- a DST day has 23 or 25 hours.
    return (start - timedelta(days=1)).replace(hour=0)


async def last_period_from_statistics(
    hass: HomeAssistant,
    entity_id: str,
    period: str,
    now: datetime,
    offset_hours: int = 0,
) -> float | None:
    """The previous period's total from long-term statistics, or None if
    the statistics don't cover both of its ends (e.g. a sensor newer than
    the previous period).

    offset_hours: savings_data books an hour at hh:01, so a period's last
    hour (23-24) lands in the statistics row after the boundary -- its
    sensors read each end an hour later (the new period is still 0 then)."""
    start = current_period_start(period, now) + timedelta(hours=offset_hours)
    previous = previous_period_start(period, current_period_start(period, now)) + timedelta(
        hours=offset_hours
    )
    sums: dict[int, float] = {}
    for end in (previous, start):
        rows = await fetch_hourly_sums(hass, [entity_id], end - timedelta(hours=1), end)
        sums.update(rows.get(entity_id, {}))
    end_ts, start_ts = int(start.timestamp()), int(previous.timestamp())
    if end_ts not in sums or start_ts not in sums:
        return None
    return round(sums[end_ts] - sums[start_ts], _DECIMALS) + 0.0  # -0.0 -> 0.0


def restored_last_period(last_state: State | None) -> float | None:
    """last_period from a restored state's attributes."""
    if last_state is None:
        return None
    value = last_state.attributes.get(LAST_PERIOD_ATTRIBUTE)
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


class LastPeriodMixin:
    """For a SensorEntity with a period: keeps last_period in
    extra_state_attributes, out of the Recorder. Call
    _async_init_last_period() from async_added_to_hass() and
    _set_last_period() when the period rolls over."""

    _unrecorded_attributes = frozenset({LAST_PERIOD_ATTRIBUTE})

    def _set_last_period(self, value: float | None) -> None:
        self._attr_extra_state_attributes = {
            LAST_PERIOD_ATTRIBUTE: None if value is None else round(value, _DECIMALS) + 0.0
        }

    def _last_period(self) -> float | None:
        return (getattr(self, "_attr_extra_state_attributes", None) or {}).get(
            LAST_PERIOD_ATTRIBUTE
        )

    def _async_init_last_period(
        self, last_state: State | None, period: str, offset_hours: int = 0
    ) -> None:
        """Restores last_period, or fills it from statistics in the
        background when nothing was restored."""
        if self._last_period() is not None:
            return
        restored = restored_last_period(last_state)
        if restored is not None:
            self._set_last_period(restored)
            return
        self._set_last_period(None)
        hass: HomeAssistant = self.hass  # type: ignore[attr-defined]
        rolled_at_start = current_period_start(period, dt_util.now())

        async def _fill() -> None:
            value = await last_period_from_statistics(
                hass, self.entity_id, period, dt_util.now(), offset_hours  # type: ignore[attr-defined]
            )
            # The period may have rolled over while waiting -- the live value wins.
            if (
                value is None
                or self._last_period() is not None
                or current_period_start(period, dt_util.now()) != rolled_at_start
            ):
                return
            self._set_last_period(value)
            self.async_write_ha_state()  # type: ignore[attr-defined]

        hass.async_create_task(_fill())
