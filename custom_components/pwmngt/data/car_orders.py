"""Issue #217: "Charge tonight" belongs to the car.

No Node-RED port -- there an order was the charger's, and unplugging the
car deleted it. Now:

- While the car is at a charger -- or away, with nothing else there -- its
  order is in that charger's ChargerControl, so the card shows it and it can
  be changed. Otherwise it waits on the car (CAR_TONIGHT_ORDER in the car's
  config subentry) and is taken up by the charger the car comes to.
- PwMngt can't see which car is plugged in: it is the charger's standard
  car until another one is picked on the card. An order placed since the car
  was plugged in is for the car that is there, whatever its name: it stays
  when the car is corrected.
- "Charge now" and a guest car's orders end when the car is unplugged.
- "Full" in the cheapest hours needs to know what is on the car. For a car
  PwMngt can't read, the last figure goes with the order (Claus 2026-12-26:
  unplugged for a moment, it charged from midnight instead). If the car has
  driven since, more is missing than planned -- it then goes on after the
  last planned hour until it is full, as any order.
- An order whose end hour passes is dropped, so it never runs another night.
- Whether the daily charge is done for the night is the car's too
  (CAR_DAILY_DONE_NIGHT).
"""

from __future__ import annotations

from datetime import date, datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from ..const import CAR_DAILY_DONE_NIGHT, CAR_TONIGHT_ORDER, CHARGER_MAX_CURRENT_A
from ..properties.car_properties import Car, async_update_car, car_by_id, cars
from .car_data import CarSessions, state_car
from .charger_command import (
    COMMAND_CHARGE,
    COMMAND_STOP,
    MODE_TONIGHT,
    NIGHT_END_HOUR,
    REASON_ORDER_RESET,
    STAGE_STOPPED,
    WAY_CHEAPEST,
    WAY_MIDNIGHT,
    WHEN_TONIGHT,
    ChargerControl,
    ChargerInputs,
    clear_fuse_pause,
    clear_order,
    has_tonight_order,
    unplug_order,
)
from .charger_data import STATE_NO_CAR

# ChargerControl.order_car until the first run (also after an update from a
# version without it): the order there is taken to be the car's.
ORDER_CAR_UNSET = ""


def order_to_dict(control: ChargerControl, max_a: int) -> dict:
    return {
        "km": control.tonight_km,
        "full": control.tonight_full,
        "night": control.tonight_night.isoformat() if control.tonight_night else None,
        "way": control.tonight_way,
        "end_hour": control.tonight_end_hour,
        "max_a": max_a,
        "soc": control.tonight_soc,
    }


def order_expired(order: dict, now: datetime) -> bool:
    try:
        night = date.fromisoformat(order["night"])
    except (KeyError, TypeError, ValueError):
        return True
    end_hour = order.get("end_hour") or NIGHT_END_HOUR
    return (now.date(), now.hour) >= (night, end_hour)


def take_order(control: ChargerControl, order: dict) -> None:
    clear_order(control, WHEN_TONIGHT)
    control.tonight_km = order.get("km")
    control.tonight_full = bool(order.get("full"))
    control.tonight_night = date.fromisoformat(order["night"])
    control.tonight_way = order.get("way") or WAY_MIDNIGHT
    control.tonight_end_hour = order.get("end_hour") or NIGHT_END_HOUR
    control.tonight_soc = order.get("soc")


def leave_order(control: ChargerControl, now: datetime) -> None:
    """The order goes with its car. A charge running for it stops: it was
    another car's."""
    clear_order(control, WHEN_TONIGHT)
    if control.fuse_paused_mode == MODE_TONIGHT:
        clear_fuse_pause(control)
    if control.command == COMMAND_CHARGE and control.mode == MODE_TONIGHT:
        control.command = COMMAND_STOP
        control.current_a = 0
        control.mode = None
        control.reason = REASON_ORDER_RESET
        control.stage = STAGE_STOPPED
        control.stage_since = now
        control.target_km = None
        control.target_full = False


def _stated_car(entry: ConfigEntry, sessions: CarSessions, cid: str, control: ChargerControl) -> Car | None:
    """The car at the charger, when its order needs a figure the user states."""
    if not control.tonight_full or control.tonight_way != WAY_CHEAPEST:
        return None
    car = sessions.current_car(entry, cid)
    return car if car is not None and not car.intelligent and car.car_id == control.order_car else None


def needs_stated(entry: ConfigEntry, sessions: CarSessions, cid: str, control: ChargerControl) -> bool:
    """Whether the order's figure is to be used: the car is back, and nothing
    newer was stated."""
    return (
        control.tonight_soc is not None
        and cid in sessions.connected()
        and sessions.session(cid).stated_at is None
        and _stated_car(entry, sessions, cid, control) is not None
    )


def carry_stated(
    entry: ConfigEntry, sessions: CarSessions, cid: str, control: ChargerControl, now: datetime
) -> None:
    """Before CarSessions.update() for a charger with a car plugged in."""
    session = sessions.session(cid)
    if (
        control.tonight_soc is None
        or session.stated_at is not None
        or _stated_car(entry, sessions, cid, control) is None
    ):
        return
    state_car(session, control.tonight_soc, None, now)
    session.stated_carried = True


def keep_stated(entry: ConfigEntry, sessions: CarSessions, cid: str, control: ChargerControl) -> None:
    """After CarSessions.update(): the figure now, with what was charged."""
    state = sessions.states.get(cid)
    if state is not None and state.known and state.soc is not None:
        if _stated_car(entry, sessions, cid, control) is not None:
            # A car taken to be empty stays so: what was charged since doesn't
            # tell what is on it after a drive.
            control.tonight_soc = 0.0 if state.assumed_empty else round(state.soc, 1)


def _done_night(car: Car | None) -> date | None:
    try:
        return date.fromisoformat(car.daily_done_night) if car and car.daily_done_night else None
    except ValueError:
        return None


def follow_cars(
    hass: HomeAssistant,
    entry: ConfigEntry,
    sessions: CarSessions,
    chargers: dict[str, ChargerInputs],
    controls: dict[str, ChargerControl],
    now: datetime,
) -> dict[str, int]:
    """Move the orders with the cars, before each run of the charger
    command. Returns the "Charger max load" to set where an order came or
    left: the current is part of the order."""
    max_loads: dict[str, int] = {}
    connected = set(sessions.connected())
    at_charger = {
        car.car_id for cid in connected if (car := sessions.current_car(entry, cid)) is not None
    }
    owners: dict[str, str | None] = {}

    # The orders that leave first, so one can move between two chargers.
    for cid, charger in chargers.items():
        control = controls[cid]
        if control.car_connected and charger.state == STATE_NO_CAR:
            unplug_order(control)
        if control.operator or charger.operator_controlled:
            # Issue #202: nothing is ordered at a charger its operator runs.
            control.order_car = ORDER_CAR_UNSET
            continue
        car = sessions.current_car(entry, cid)
        if car is not None and cid not in connected and car.car_id in at_charger:
            car = None
        owner = owners[cid] = car.car_id if car else None
        before = control.order_car
        if before == owner:
            continue
        control.order_car = owner
        if before == ORDER_CAR_UNSET:
            continue
        if not (control.daily_done_here and cid in connected):
            control.daily_done_night = _done_night(car)
        stays = before is None or (control.tonight_here and cid in connected)
        if has_tonight_order(control) and not stays:
            if car_by_id(entry, before) is not None:
                async_update_car(
                    hass, entry, before, {CAR_TONIGHT_ORDER: order_to_dict(control, charger.manual_max_a)}
                )
            leave_order(control, now)
            max_loads[cid] = CHARGER_MAX_CURRENT_A
        else:
            # Another car: the figure was the first one's.
            control.tonight_soc = None

    at = {owner: cid for cid, owner in owners.items() if owner is not None and cid not in connected}
    at |= {owner: cid for cid, owner in owners.items() if owner is not None and cid in connected}
    for car in cars(entry):
        order = car.tonight_order
        if not order:
            continue
        cid = at.get(car.car_id)
        if order_expired(order, now):
            async_update_car(hass, entry, car.car_id, {CAR_TONIGHT_ORDER: None})
        elif cid is not None:
            # An order placed at the charger meanwhile replaces it.
            if not has_tonight_order(controls[cid]):
                take_order(controls[cid], order)
                max_loads[cid] = int(order.get("max_a") or CHARGER_MAX_CURRENT_A)
            async_update_car(hass, entry, car.car_id, {CAR_TONIGHT_ORDER: None})
    return max_loads


def remember_daily_done(
    hass: HomeAssistant,
    entry: ConfigEntry,
    sessions: CarSessions,
    controls: dict[str, ChargerControl],
    before: dict[str, date | None],
) -> None:
    """After a run: a daily charge that was just done is noted on the car."""
    for cid, control in controls.items():
        if control.daily_done_night is None or control.daily_done_night == before.get(cid):
            continue
        control.daily_done_here = True
        car = sessions.current_car(entry, cid)
        if car is not None:
            async_update_car(
                hass, entry, car.car_id, {CAR_DAILY_DONE_NIGHT: control.daily_done_night.isoformat()}
            )


def waiting_orders(entry: ConfigEntry) -> list[dict]:
    """For the card: the orders that wait for a car no charger shows."""
    return [
        {"car": car.name, "car_id": car.car_id, "km": order.get("km"), "full": bool(order.get("full"))}
        for car in cars(entry)
        if (order := car.tonight_order)
    ]
