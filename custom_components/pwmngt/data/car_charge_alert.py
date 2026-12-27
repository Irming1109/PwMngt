"""Tells the user when a car doesn't charge as planned at night (issue
#229, Claus 2026-12-27) -- a push message to the phones picked in the
options, and a Repair. Not a Node-RED port.

The night to 2026-12-27 the charger tried a car three times, it took no
power, and the charge ended as "car full" with 10.6 kWh missing: nobody
was told. The charger command (data/charger_command.py) marks what went
wrong on ChargerControl.charge_failure; here it is held against what the
night plan still misses (data/car_night_plan.py):

- FAILURE_NOT_STARTING: no charge after the start and WAKE_MAX times off
  and on -- told from MISSING_MIN_KWH missing.
- FAILURE_STOPPED_EARLY: the car stopped by itself -- told when more than
  EARLY_SHARE of the planned kWh is missing too.

Only "Charge tonight" and the daily charge, and only while "Charger
control" is on. Nothing is told when a full car can't be told from a
fault: "Full" on a car whose battery isn't known, and the daily km of such
a car -- it is often full before its limit. Nor when a car that doesn't
report its battery itself has charged this night and then stops: the
figure entered for it was most likely wrong (Claus 2026-12-27). A pause
PwMngt makes itself (fuse, plan) never sets charge_failure.

Once per car and night, also over a restart (ChargerControl.alert). The
Repair goes when the car charges again or is unplugged. Its title and
description are also the push message's, in Home Assistant's language.
"""

from __future__ import annotations

import logging
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from ..const import CAR_GUEST, DOMAIN
from ..helpers.phone_helper import picked_phones
from ..properties.car_properties import Car
from .car_data import CHARGE_EFFICIENCY, CarState
from .car_night_plan import NightPlan, remaining_kwh
from .charger_command import (
    FAILURE_NOT_STARTING,
    FAILURE_STOPPED_EARLY,
    MODE_DAILY,
    PLANNED_MODES,
    ChargerControl,
    ChargerInputs,
    is_charging,
)
from .charger_data import STATE_NO_CAR

LOGGER = logging.getLogger(__name__)

MISSING_MIN_KWH = 1.0
EARLY_SHARE = 0.15
# From this much delivered by the plan, the car has charged this night.
CHARGED_MIN_KWH = 0.5

_ISSUE_KEYS = {
    FAILURE_NOT_STARTING: "car_not_starting",
    FAILURE_STOPPED_EARLY: "car_stopped_early",
}


# ---------------------------------------------------------------------------
# Pure calculations.
# ---------------------------------------------------------------------------


def missing_kwh(
    plan: NightPlan | None,
    charger: ChargerInputs,
    control: ChargerControl,
    car: Car | None,
    car_state: CarState,
) -> float | None:
    """What the night's charge still misses (kWh from the charger) -- None
    when a full car can't be told from a fault, so nobody is told."""
    if plan is None or plan.mode not in PLANNED_MODES:
        return None
    if may_be_full(plan, charger, control, car, car_state):
        return None
    left = remaining_kwh(plan, charger, control, car, car_state)
    if left is None or plan.full:
        return left
    if car is not None and car.battery_kwh and car_state.known and car_state.soc is not None:
        room = max(0.0, car.charge_limit - car_state.soc) / 100 * car.battery_kwh / CHARGE_EFFICIENCY
        return min(left, room)
    return None if plan.mode == MODE_DAILY else left


def may_be_full(
    plan: NightPlan,
    charger: ChargerInputs,
    control: ChargerControl,
    car: Car | None,
    car_state: CarState,
) -> bool:
    """The car has charged this night, and what is missing isn't the car's
    own figure -- so it has probably just become full."""
    if car is not None and car.intelligent and car_state.known:
        return False
    left = remaining_kwh(plan, charger, control, car, car_state)
    return left is not None and (plan.kwh or 0.0) - left >= CHARGED_MIN_KWH


def should_tell(failure: str | None, missing: float | None, planned: float | None) -> bool:
    """Whether the user is to be told about a charge that failed."""
    if failure is None or missing is None or missing < MISSING_MIN_KWH:
        return False
    return failure == FAILURE_NOT_STARTING or missing > EARLY_SHARE * (planned or 0.0)


def shown_alert(control: ChargerControl) -> dict | None:
    """For the charger card: what the user was told, while it still holds."""
    if not control.alert or not control.alert["open"]:
        return None
    return {key: control.alert.get(key) for key in ("key", "car_name", "kwh", "at")}


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


def _issue_id(charger_id: str) -> str:
    return f"car_not_charging_{charger_id}"


class CarChargeAlerts:
    """Looks at every run of the charger command."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        # Chargers whose Repair is shown -- Home Assistant drops it at a
        # restart, so it is made again from ChargerControl.alert.
        self._shown: set[str] = set()

    @callback
    def check(
        self,
        charger_id: str,
        name: str,
        charger: ChargerInputs,
        controls: dict[str, ChargerControl],
        car: Car | None,
        plan: NightPlan | None,
        missing: float | None,
        now: datetime,
    ) -> str | None:
        """After a run; missing is from before it, as the run removes a
        finished order. Returns a logbook line when the user is told."""
        control = controls[charger_id]
        failure, control.charge_failure = control.charge_failure, None
        if control.alert and control.alert["open"] and (is_charging(charger) or charger.state == STATE_NO_CAR):
            control.alert["open"] = False
        if plan is not None and should_tell(failure, missing, plan.kwh):
            # A guest car has no id: it is the one at this charger.
            car_key = car.car_id if car is not None else f"{CAR_GUEST}_{charger_id}"
            if not any(
                other.alert and (other.alert["night"], other.alert["car"]) == (plan.night, car_key)
                for other in controls.values()
            ):
                control.alert = {
                    "night": plan.night,
                    "car": car_key,
                    "open": True,
                    "key": _ISSUE_KEYS[failure],
                    "car_name": car.name if car is not None else None,
                    "charger": name,
                    "kwh": round(missing, 1),
                    "at": now.isoformat(),
                }
                self._shown.add(charger_id)
                self._hass.async_create_task(self._async_tell(charger_id, dict(control.alert), push=True))
                return f"told the user: {failure}, {missing:.1f} kWh missing"
        is_open = bool(control.alert and control.alert["open"])
        if is_open and charger_id not in self._shown:
            self._shown.add(charger_id)
            self._hass.async_create_task(self._async_tell(charger_id, dict(control.alert), push=False))
        elif not is_open and charger_id in self._shown:
            self._shown.discard(charger_id)
            ir.async_delete_issue(self._hass, DOMAIN, _issue_id(charger_id))
        return None

    async def _async_tell(self, charger_id: str, alert: dict, push: bool) -> None:
        language = self._hass.config.language
        kwh = f"{alert['kwh']:.1f}"
        placeholders = {
            "car": alert["car_name"] or await self._async_guest_name(language),
            "charger": alert["charger"],
            "kwh": kwh.replace(".", ",") if language == "da" else kwh,
        }
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            _issue_id(charger_id),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=alert["key"],
            translation_placeholders=placeholders,
        )
        if charger_id not in self._shown:
            # The car charged again or was unplugged meanwhile.
            ir.async_delete_issue(self._hass, DOMAIN, _issue_id(charger_id))
        if push:
            await self._async_push(charger_id, alert["key"], placeholders, language)

    async def _async_guest_name(self, language: str) -> str:
        texts = await async_get_translations(self._hass, language, "entity", [DOMAIN])
        return texts.get(f"component.{DOMAIN}.entity.select.car.state.{CAR_GUEST}", CAR_GUEST)

    async def _async_push(self, charger_id: str, key: str, placeholders: dict[str, str], language: str) -> None:
        targets = picked_phones(self._entry)
        if not targets:
            return
        texts = await async_get_translations(self._hass, language, "issues", [DOMAIN])
        prefix = f"component.{DOMAIN}.issues.{key}"
        title = texts.get(f"{prefix}.title", "PwMngt")
        message = texts.get(f"{prefix}.description", key)
        for name, value in placeholders.items():
            title = title.replace(f"{{{name}}}", value)
            message = message.replace(f"{{{name}}}", value)
        for target in targets:
            if not self._hass.services.has_service("notify", target):
                LOGGER.warning("Phone notify.%s picked for messages doesn't exist", target)
                continue
            try:
                await self._hass.services.async_call(
                    "notify",
                    target,
                    {
                        "title": title,
                        "message": message,
                        # ttl and priority: Android delivers it at once on a
                        # sleeping phone. The tag replaces an older message.
                        "data": {"tag": f"{DOMAIN}_{_issue_id(charger_id)}", "ttl": 0, "priority": "high"},
                    },
                    blocking=True,
                )
            except Exception:  # noqa: BLE001 -- the other phones still get it
                LOGGER.exception("Message to notify.%s failed", target)
