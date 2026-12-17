"""Easee writer (issue #199).

Port of Node-RED's Easee service calls on tab "Ladebokse" (Claus's export
30-10-2026):
- Start ("Start ladeboks X (6A)"): easee.set_circuit_dynamic_limit 6 A on
  1 or 3 phases, then after 10 s "Turn on payload" -- switch.turn_on on
  the charger's "Charger enabled".
- Running ("Ladebokse fortsat ladning", "Faseskift"): only the dynamic
  circuit limit. One phase is the current on L1 and 0 A on L2/L3; that is
  also how an Easee is switched between 1 and 3 phases.
- Stop ("Stop ladeboks X", "Lås ladeboks X"): 0 A on all three, then
  "Turn off payload" -- switch.turn_off on "Charger enabled".

Why the charger is turned off, not only set to 0 A (Claus's history,
2026-12-07/08): the dynamic limit doesn't hold -- after the car was
unplugged it read 40 A again (Easee: a limit without timeToLive lasts
"until the car is unplugged", and a charger restart sets 40 A). The next
car plugged in was held back only by the charger being off
(reason_for_no_current "charger_disabled"). Turning it on doesn't end the
session; the session energy starts at 0 when a car is plugged in.

Node-RED named the charger by its serial number (global context
"Easee_1"/"Easee_2", text.ladeboks_X_easee_sn); the Easee integration
takes the charger's device, and "Charger enabled" is found on it by
(platform, translation_key) -- PwMngt already knows both.

Like Node-RED, this assumes each charger has a circuit of its own: the
limit is the circuit's, so two chargers on one circuit would share it.
"""

from __future__ import annotations

import asyncio

from homeassistant.const import STATE_OFF, STATE_ON

from ..const import CHARGER_ROLE_ENABLED, CHARGER_ROLE_SET_CURRENT
from ..properties import charger_properties
from .writer import ChargerWriter, WantedCharge

EASEE_DOMAIN = "easee"
SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT = "set_circuit_dynamic_limit"
# Node-RED's "10 sek" delay between the 6 A start and turning the charger on.
ENABLE_DELAY_SECONDS = 10


class EaseeWriter(ChargerWriter):
    def _device_id(self) -> str | None:
        return charger_properties.charger_device_id(self.hass, self.entry, self.charger_id)

    def is_configured(self) -> bool:
        return (
            self._device_id() is not None
            and CHARGER_ROLE_ENABLED in self._entity_ids()
            and self.hass.services.has_service(EASEE_DOMAIN, SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT)
        )

    async def async_write(self, wanted: WantedCharge) -> None:
        enabled = self._entity_ids()[CHARGER_ROLE_ENABLED]
        if not wanted.charge:
            await self._async_set_limit(0, 0)
            if self._state(enabled) != STATE_OFF:
                await self._async_switch("turn_off", enabled)
            return
        # Without ordered phases the car takes what it can on all three.
        await self._async_set_limit(wanted.current_a, wanted.current_a if wanted.phases != 1 else 0)
        if self._state(enabled) != STATE_ON:
            await asyncio.sleep(ENABLE_DELAY_SECONDS)
            await self._async_switch("turn_on", enabled)

    def follows(self, wanted: WantedCharge) -> bool | None:
        ids = self._entity_ids()
        enabled = self._state(ids.get(CHARGER_ROLE_ENABLED))
        if enabled not in (STATE_ON, STATE_OFF):
            return None
        if not wanted.charge:
            # Off is what holds a car back; the limit may read 40 A again
            # after an unplug.
            return enabled == STATE_OFF
        # The dynamic circuit limit (L1) -- unclamped here, unlike
        # charger_data's set current, so a limit left at 40 A doesn't pass
        # for 16 A.
        limit = self._float(ids.get(CHARGER_ROLE_SET_CURRENT))
        if limit is None:
            return None
        return enabled == STATE_ON and round(limit) == wanted.current_a

    async def _async_set_limit(self, current_p1: int, current_p2_p3: int) -> None:
        await self.hass.services.async_call(
            EASEE_DOMAIN,
            SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT,
            {
                "device_id": self._device_id(),
                "current_p1": current_p1,
                "current_p2": current_p2_p3,
                "current_p3": current_p2_p3,
            },
            blocking=True,
        )

    async def _async_switch(self, service: str, entity_id: str) -> None:
        await self.hass.services.async_call("switch", service, {"entity_id": entity_id}, blocking=True)
