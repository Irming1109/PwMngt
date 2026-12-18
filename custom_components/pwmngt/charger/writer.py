"""Base class for the brand writers that carry a charger's Charger command
to the charger (issue #199).

Port of the execution side of Claus's Node-RED charging control (tab
"Ladebokse", export 30-10-2026): the subflows "Start ladeboks X (6A)",
"Stop ladeboks X", "Faseskift" and "Ladebokse fortsat ladning" end in a
"Ladeboks type" switch node and one service call per brand. A brand
writer (charger/easee.py, charger/wallbox.py) is the PwMngt version of
those service calls; when it is called is decided in one place,
charger/control.py, and what to write in data/charger_command.py.

A writer only translates: it gets the wanted state (WantedCharge) and
brings the charger there, and it can tell whether the charger follows.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from ..helpers.state_helper import read_float_state
from ..properties import charger_properties


@dataclass(frozen=True)
class WantedCharge:
    """What a charger should do: charge with current_a on phases (None =
    as many as the car takes), or stop (current_a 0)."""

    charge: bool
    current_a: int = 0
    phases: int | None = None

    def describe(self) -> str:
        if not self.charge:
            return "stop"
        phases = f", {self.phases} phase(s)" if self.phases else ""
        return f"{self.current_a} A{phases}"


STOP = WantedCharge(charge=False)


class ChargerWriter:
    """Writes the wanted state to one brand of charger."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> None:
        self.hass = hass
        self.entry = entry
        self.charger_id = charger_id

    def is_configured(self) -> bool:
        """True when the charger's entities/device are found. While False,
        charger/control.py writes nothing to this charger."""
        return False

    async def async_write(self, wanted: WantedCharge) -> None:
        """Bring the charger to `wanted`. Raises when a service call fails."""

    def follows(self, wanted: WantedCharge) -> bool | None:
        """Whether the charger runs `wanted` now, read from its own
        entities -- None when that can't be told."""
        return None

    async def async_secure(self) -> bool:
        """Keep the next car from starting by itself while the command is
        stop and no car is connected. True when something was written."""
        return False

    # -- helpers for the brands ---------------------------------------------

    def _entity_ids(self) -> dict[str, str]:
        return charger_properties.charger_entities(self.hass, self.entry, self.charger_id).entity_ids

    def _float(self, entity_id: str | None) -> float | None:
        return read_float_state(self.hass.states.get(entity_id)) if entity_id else None

    def _state(self, entity_id: str | None) -> str | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state.state if state is not None else None
