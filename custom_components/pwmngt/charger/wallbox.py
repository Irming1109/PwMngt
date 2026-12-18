"""Wallbox writer (issue #199).

Port of Node-RED's Wallbox service calls on tab "Ladebokse" (Claus's
export 30-10-2026): "Wallbox lås op" + "Wallbox unpause" + "Indstil
Wallbox til 6A" (start), "Indstil Wallbox til ny styrke" ("Ladebokse
fortsat ladning") and "Wallbox Pause" (stop). The Wallbox integration's
pause/resume switch is on while the charger may charge.

A Wallbox can't switch phases (data/charger_command.py never asks it
to), so the phases are not written.

With no car connected the Wallbox is locked (Node-RED's "Lås ladeboks X"):
an unlocked one starts by itself when a car is plugged in (Kasper's HA
2026-12-18). A start unlocks it.

A stop is followed whenever the Wallbox doesn't charge, and only a
charging Wallbox is paused (Kasper's HA 2026-12-17): its cloud refuses to
pause a charger that doesn't charge ("Waiting for car demand" -- a full
car), and with no car the pause/resume switch is unavailable. Before, that
was taken as a charger that doesn't follow, and raised a Repair. A car
that starts drawing under a stop is caught by the follow check, which then
pauses it.
"""

from __future__ import annotations

from homeassistant.const import STATE_OFF, STATE_ON

from ..const import (
    CHARGER_ROLE_CURRENT_SETTING,
    CHARGER_ROLE_LOCK,
    CHARGER_ROLE_PAUSE_RESUME,
    CHARGER_ROLE_POWER,
    CHARGER_ROLE_STATUS,
)
from .writer import ChargerWriter, WantedCharge

_STATE_LOCKED = "locked"
_STATE_UNLOCKED = "unlocked"
# The Wallbox's status when it is unlocked with no car connected.
_STATUS_READY = "Ready"
# Below this the Wallbox counts as not charging (W).
_CHARGING_MIN_W = 100.0


class WallboxWriter(ChargerWriter):
    def is_configured(self) -> bool:
        ids = self._entity_ids()
        return CHARGER_ROLE_CURRENT_SETTING in ids and CHARGER_ROLE_PAUSE_RESUME in ids

    async def async_write(self, wanted: WantedCharge) -> None:
        ids = self._entity_ids()
        pause_resume = ids[CHARGER_ROLE_PAUSE_RESUME]
        if not wanted.charge:
            # Paused also when its power can't be read -- only a Wallbox
            # known not to charge is left alone.
            if self._charging() is not False:
                await self._async_call("switch", "turn_off", pause_resume)
            return
        lock = ids.get(CHARGER_ROLE_LOCK)
        if self._state(lock) == _STATE_LOCKED:
            await self._async_call("lock", "unlock", lock)
        current_setting = ids[CHARGER_ROLE_CURRENT_SETTING]
        if self._float(current_setting) != wanted.current_a:
            await self._async_call("number", "set_value", current_setting, {"value": wanted.current_a})
        if self._state(pause_resume) != STATE_ON:
            await self._async_call("switch", "turn_on", pause_resume)

    def follows(self, wanted: WantedCharge) -> bool | None:
        ids = self._entity_ids()
        resumed = self._state(ids.get(CHARGER_ROLE_PAUSE_RESUME))
        if not wanted.charge:
            charging = self._charging()
            if charging is None:
                return None if resumed not in (STATE_ON, STATE_OFF) else resumed == STATE_OFF
            return not charging
        if resumed not in (STATE_ON, STATE_OFF):
            return None
        current = self._float(ids.get(CHARGER_ROLE_CURRENT_SETTING))
        if current is None:
            return None
        return resumed == STATE_ON and round(current) == wanted.current_a

    async def async_secure(self) -> bool:
        ids = self._entity_ids()
        lock = ids.get(CHARGER_ROLE_LOCK)
        if self._state(ids.get(CHARGER_ROLE_STATUS)) != _STATUS_READY or self._state(lock) != _STATE_UNLOCKED:
            return False
        await self._async_call("lock", "lock", lock)
        return True

    def _charging(self) -> bool | None:
        """Whether the Wallbox charges now -- None when its power can't be
        read. Its charging power is in kW."""
        entity_id = self._entity_ids().get(CHARGER_ROLE_POWER)
        state = self.hass.states.get(entity_id) if entity_id else None
        power = self._float(entity_id)
        if state is None or power is None:
            return None
        if state.attributes.get("unit_of_measurement") == "kW":
            power *= 1000
        return power >= _CHARGING_MIN_W

    async def _async_call(self, domain: str, service: str, entity_id: str, data: dict | None = None) -> None:
        await self.hass.services.async_call(
            domain, service, {"entity_id": entity_id, **(data or {})}, blocking=True
        )
