"""Easee writer (issue #199).

Port of Node-RED's Easee service calls on tab "Ladebokse" (Claus's export
30-10-2026): "Indstil easee 6A 1F/3F" (start and "Faseskift"), "Indstil
Easee 1F/3F" ("Ladebokse fortsat ladning") and "Indstil easee 0A" (stop)
-- all easee.set_circuit_dynamic_limit. One phase is the current on L1
and 0 A on L2/L3; that is also how an Easee is switched between 1 and 3
phases. A stop is 0 A on all three.

Node-RED named the charger by its serial number (global context
"Easee_1"/"Easee_2"); the Easee integration takes the charger's device,
which PwMngt already knows (charger_properties.charger_device_id()).

Like Node-RED, this assumes each charger has a circuit of its own: the
limit is the circuit's, so two chargers on one circuit would share it.
"""

from __future__ import annotations

from ..const import CHARGER_ROLE_SET_CURRENT
from ..properties import charger_properties
from .writer import ChargerWriter, WantedCharge

EASEE_DOMAIN = "easee"
SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT = "set_circuit_dynamic_limit"


class EaseeWriter(ChargerWriter):
    def _device_id(self) -> str | None:
        return charger_properties.charger_device_id(self.hass, self.entry, self.charger_id)

    def is_configured(self) -> bool:
        return self._device_id() is not None and self.hass.services.has_service(
            EASEE_DOMAIN, SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT
        )

    async def async_write(self, wanted: WantedCharge) -> None:
        current = wanted.current_a if wanted.charge else 0
        # Without ordered phases the car takes what it can on all three.
        other_phases = current if wanted.phases != 1 else 0
        await self.hass.services.async_call(
            EASEE_DOMAIN,
            SERVICE_SET_CIRCUIT_DYNAMIC_LIMIT,
            {
                "device_id": self._device_id(),
                "current_p1": current,
                "current_p2": other_phases,
                "current_p3": other_phases,
            },
            blocking=True,
        )

    def follows(self, wanted: WantedCharge) -> bool | None:
        # The dynamic circuit limit (L1) -- unclamped here, unlike
        # charger_data's set current, so a limit Node-RED left at 40 A
        # doesn't pass for 16 A.
        limit = self._float(self._entity_ids().get(CHARGER_ROLE_SET_CURRENT))
        if limit is None:
            return None
        return round(limit) == (wanted.current_a if wanted.charge else 0)
