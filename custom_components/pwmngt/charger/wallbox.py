"""Wallbox writer (issue #199).

Port of Node-RED's Wallbox service calls on tab "Ladebokse" (Claus's
export 30-10-2026): "Wallbox lås op" + "Wallbox unpause" + "Indstil
Wallbox til 6A" (start), "Indstil Wallbox til ny styrke" ("Ladebokse
fortsat ladning") and "Wallbox Pause" (stop). The Wallbox integration's
pause/resume switch is on while the charger may charge.

A Wallbox can't switch phases (data/charger_command.py never asks it
to), so the phases are not written. Node-RED's "Lås ladeboks X" (lock
the charger) has no counterpart: PwMngt only pauses.
"""

from __future__ import annotations

from homeassistant.const import STATE_OFF, STATE_ON

from ..const import CHARGER_ROLE_CURRENT_SETTING, CHARGER_ROLE_LOCK, CHARGER_ROLE_PAUSE_RESUME
from .writer import ChargerWriter, WantedCharge

_STATE_LOCKED = "locked"


class WallboxWriter(ChargerWriter):
    def is_configured(self) -> bool:
        ids = self._entity_ids()
        return CHARGER_ROLE_CURRENT_SETTING in ids and CHARGER_ROLE_PAUSE_RESUME in ids

    async def async_write(self, wanted: WantedCharge) -> None:
        ids = self._entity_ids()
        pause_resume = ids[CHARGER_ROLE_PAUSE_RESUME]
        if not wanted.charge:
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
        if resumed not in (STATE_ON, STATE_OFF):
            return None
        if not wanted.charge:
            return resumed == STATE_OFF
        current = self._float(ids.get(CHARGER_ROLE_CURRENT_SETTING))
        if current is None:
            return None
        return resumed == STATE_ON and round(current) == wanted.current_a

    async def _async_call(self, domain: str, service: str, entity_id: str, data: dict | None = None) -> None:
        await self.hass.services.async_call(
            domain, service, {"entity_id": entity_id, **(data or {})}, blocking=True
        )
