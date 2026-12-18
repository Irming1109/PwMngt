"""Charger control -- the switch on PwM EV that lets PwMngt write to the
car chargers itself, and the one place that decides when it writes
(issue #199).

No Node-RED port of its own: it takes over the execution side of Claus's
charging control (see charger/writer.py), built like Inverter control
(inverter/control.py). One switch for every charger (Claus 2026-12-17):
either PwMngt or Node-RED steers all chargers, never one each -- the
split between two chargers is calculated for both at once. Node-RED
checks the switch itself and sends nothing while it is on.

While the switch is on, for each charger with a writer:
- The charger's Charger command (data/charger_command.py) is written at
  every change of charge/stop, current or phases -- the command decides
  how often that is (at most every 45 s, at once for the fuse). At
  startup and when the switch is turned on, a charger that already runs
  the command isn't written to (an Easee write is a cloud API call).
- WRITE_CHECK_AFTER after a new command is written, then every
  FOLLOW_CHECK_AFTER while the command stands (also after a resend), the
  charger's own entities must show the command; if
  not, it is written again, at most FOLLOW_MAX_RESENDS times in a row,
  then a Repair (also when the writes fail). The Repair goes when the
  charger follows. Checking on, not only after a write, catches a charger
  that drifts by itself -- an Easee's limit goes back to 40 A when a car
  is unplugged -- or is changed from its own app.
- A charger run by its operator (Enkel Energi, issue #202) is left alone:
  nothing is written, not even the stop when the switch is turned off.
  When it is back with Easee, its Charger command is written again -- a
  stop at once, as a plugged-in car starts by itself when the operator's
  authorization goes.
- The logbook gets the starts, stops, phase switches, resends and
  failures -- not the current adjustments.
- Under a stop with no car connected, the writer may secure the charger
  (a Wallbox is locked), so the next car doesn't start by itself.
- The first check comes soon after a write: Easee's integration logs a
  failing set_circuit_dynamic_limit without raising it, so a write can
  fail unseen (Claus 2026-12-17: 13 A failed and took 3 min to resend).

Turned off, every charger is stopped once (Claus 2026-12-17): Node-RED
starts afresh from its own decisions, rather than taking over a charge
PwMngt left running.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.components.logbook import async_log_entry
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import event
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.restore_state import RestoreEntity

from ..const import DOMAIN
from ..data.charger_command import REASON_OPERATOR
from ..devices import ev_device_info, installed_chargers
from ..properties import charger_properties
from .easee import EaseeWriter
from .wallbox import WallboxWriter
from .writer import STOP, ChargerWriter, WantedCharge

LOGGER = logging.getLogger(__name__)

# Charger type (the "<id>_type" select's option) -> its writer. "Other"
# (issue #89) is only watched.
CHARGER_WRITERS: dict[str, type[ChargerWriter]] = {
    "Easee": EaseeWriter,
    "Wallbox": WallboxWriter,
}

FOLLOW_CHECK_AFTER = timedelta(minutes=3)
# An Easee shows a new limit within seconds; an Easee start enables the
# charger 10 s into the write, before this counts.
WRITE_CHECK_AFTER = timedelta(seconds=30)
FOLLOW_MAX_RESENDS = 2

# The switch's "status" attribute (translated in strings.json under
# entity.switch.charger_control.state_attributes.status).
STATUS_OFF = "off"
STATUS_ACTIVE = "active"
STATUS_NO_WRITER = "no_writer"
STATUS_WRITE_FAILED = "write_failed"
STATUS_NOT_FOLLOWING = "not_following"

ISSUE_CHARGER_NOT_FOLLOWING = "charger_not_following"

ATTR_STATUS = "status"
ATTR_WRITTEN = "written"

_COMMAND_CHARGE = "charge"
_COMMAND_STOP = "stop"


def issue_id(charger_id: str) -> str:
    return f"{ISSUE_CHARGER_NOT_FOLLOWING}_{charger_id}"


def wanted_from_command(state) -> WantedCharge | None:
    """The Charger command sensor's state as a WantedCharge, or None
    while it has none."""
    if state is None or state.state not in (_COMMAND_CHARGE, _COMMAND_STOP):
        return None
    if state.state == _COMMAND_STOP:
        return STOP
    current = state.attributes.get("current_a")
    phases = state.attributes.get("phases")
    if not isinstance(current, (int, float)) or current <= 0:
        return STOP
    return WantedCharge(
        charge=True,
        current_a=int(current),
        phases=int(phases) if isinstance(phases, (int, float)) and phases in (1, 3) else None,
    )


def is_event(previous: WantedCharge | None, wanted: WantedCharge) -> bool:
    """A start, a stop or a phase switch -- for the logbook; a new current
    alone isn't."""
    return previous is None or previous.charge != wanted.charge or previous.phases != wanted.phases


class _ChargerState:
    """What control keeps per charger."""

    def __init__(self) -> None:
        self.writer: ChargerWriter | None = None
        self.writer_type: str | None = None
        self.written: WantedCharge | None = None
        self.write_failed = False
        self.resends = 0
        self.not_following = False
        self.operator = False
        self.cancel_check = None

    def cancel(self) -> None:
        if self.cancel_check is not None:
            self.cancel_check()
            self.cancel_check = None


class PwMngtChargerControlSwitch(SwitchEntity, RestoreEntity):
    """Charger control -- see the module docstring."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, description: SwitchEntityDescription, entry: ConfigEntry) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_ev_{description.key}"
        self._attr_device_info = ev_device_info(entry)
        self._attr_is_on = False
        self._entry = entry
        self._chargers = installed_chargers(entry)
        self._names = {charger["id"]: charger["name"] for charger in self._chargers}
        self._states = {charger["id"]: _ChargerState() for charger in self._chargers}
        self._cancel_command_tracking = None
        # Writes are service calls; one sync at a time keeps them in order.
        # An Easee start holds it for 10 s (charger/easee.py) -- the other
        # charger's next write waits that long.
        self._lock = asyncio.Lock()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            ATTR_STATUS: self._status(),
            ATTR_WRITTEN: {
                charger_id: state.written.describe() if state.written else None
                for charger_id, state in self._states.items()
            },
        }

    def _status(self) -> str:
        if not self._attr_is_on:
            return STATUS_OFF
        states = self._states.values()
        if any(state.not_following for state in states):
            return STATUS_NOT_FOLLOWING
        if any(state.write_failed for state in states):
            return STATUS_WRITE_FAILED
        if states and all(state.writer is None for state in states):
            return STATUS_NO_WRITER
        return STATUS_ACTIVE

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._attr_is_on = last_state.state == STATE_ON
        self.async_on_remove(self._cancel_all)

        # The chargers' own entities -- and the command sensors -- may not
        # be loaded before Home Assistant has started.
        if self.hass.is_running:
            self._start_tracking()
            self.hass.async_create_task(self._async_sync_all(startup=True))
        else:
            cancel_started = None

            async def _sync_when_started(_event) -> None:
                nonlocal cancel_started
                cancel_started = None
                self._start_tracking()
                await self._async_sync_all(startup=True)

            cancel_started = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _sync_when_started)

            @callback
            def _remove_started_listener() -> None:
                if cancel_started is not None:
                    cancel_started()

            self.async_on_remove(_remove_started_listener)

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self._attr_is_on:
            return
        LOGGER.info("%s turned on", self.entity_id)
        self._attr_is_on = True
        for state in self._states.values():
            state.written = None
        await self._async_sync_all(startup=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if not self._attr_is_on:
            return
        LOGGER.info("%s turned off", self.entity_id)
        async with self._lock:
            self._attr_is_on = False
            for charger_id, state in self._states.items():
                state.cancel()
                ir.async_delete_issue(self.hass, DOMAIN, issue_id(charger_id))
                writer = self._writer(charger_id)
                if writer is not None and not self._operator_controlled(charger_id):
                    await self._async_write(charger_id, writer, STOP, "Charger control off: stop")
                state.written = None
                state.write_failed = False
                state.not_following = False
                state.resends = 0
            self.async_write_ha_state()

    # -- triggers ------------------------------------------------------------

    @callback
    def _start_tracking(self) -> None:
        entity_ids = [entity_id for entity_id in map(self._command_entity_id, self._states) if entity_id]
        if entity_ids:
            self._cancel_command_tracking = event.async_track_state_change_event(
                self.hass, entity_ids, self._handle_command_change
            )

    @callback
    def _handle_command_change(self, state_event) -> None:
        if not self._attr_is_on:
            return
        entity_id = state_event.data.get("entity_id")
        for charger_id in self._states:
            if self._command_entity_id(charger_id) == entity_id:
                self.hass.async_create_task(self._async_sync(charger_id, startup=False))

    @callback
    def _cancel_all(self) -> None:
        if self._cancel_command_tracking is not None:
            self._cancel_command_tracking()
            self._cancel_command_tracking = None
        for state in self._states.values():
            state.cancel()

    def _command_entity_id(self, charger_id: str) -> str | None:
        return er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self._entry.entry_id}_{charger_id}_charger_command"
        )

    def _writer(self, charger_id: str) -> ChargerWriter | None:
        """The writer for the charger's type, or None when it has none or
        its entities aren't found."""
        state = self._states[charger_id]
        charger_type = charger_properties.charger_type(self.hass, self._entry, charger_id) or ""
        if charger_type != state.writer_type:
            writer_class = CHARGER_WRITERS.get(charger_type)
            state.writer = writer_class(self.hass, self._entry, charger_id) if writer_class else None
            state.writer_type = charger_type
        if state.writer is None or not state.writer.is_configured():
            return None
        return state.writer

    def _operator_controlled(self, charger_id: str) -> bool:
        """Issue #202: whether the charger's operator runs it -- read now,
        else (the Easee integration is loading) as the command knew it."""
        controlled = charger_properties.operator_controlled(self.hass, self._entry, charger_id)
        if controlled is not None:
            return controlled
        entity_id = self._command_entity_id(charger_id)
        command = self.hass.states.get(entity_id) if entity_id else None
        return command is not None and command.attributes.get("reason") == REASON_OPERATOR

    @callback
    def _leave_to_operator(self, charger_id: str) -> None:
        """Forget what was written, so nothing is checked or sent again."""
        state = self._states[charger_id]
        state.cancel()
        state.written = None
        state.write_failed = False
        state.not_following = False
        state.resends = 0
        ir.async_delete_issue(self.hass, DOMAIN, issue_id(charger_id))
        if not state.operator:
            state.operator = True
            self._log(charger_id, "run by its operator (Enkel Energi) -- PwMngt leaves it alone")
        self.async_write_ha_state()

    # -- syncing -------------------------------------------------------------

    async def _async_sync_all(self, startup: bool) -> None:
        for charger_id in self._states:
            await self._async_sync(charger_id, startup)
        self.async_write_ha_state()

    async def _async_sync(self, charger_id: str, startup: bool) -> None:
        """Bring one charger in line with its Charger command."""
        async with self._lock:
            if not self._attr_is_on:
                return
            if self._operator_controlled(charger_id):
                self._leave_to_operator(charger_id)
                return
            writer = self._writer(charger_id)
            command_entity_id = self._command_entity_id(charger_id)
            wanted = wanted_from_command(self.hass.states.get(command_entity_id) if command_entity_id else None)
            if writer is None or wanted is None:
                self.async_write_ha_state()
                return
            state = self._states[charger_id]
            if state.operator:
                state.operator = False
                self._log(charger_id, "back from its operator -- PwMngt controls it again")
                # As at startup: no write when it already does as wanted.
                startup = True
            if not wanted.charge:
                await self._async_secure(charger_id, writer)
            if wanted == state.written:
                return
            if startup and writer.follows(wanted):
                state.written = wanted
                self._schedule_check(charger_id)
                self.async_write_ha_state()
                return
            state.resends = 0
            description = wanted.describe() if is_event(state.written, wanted) else None
            await self._async_write(charger_id, writer, wanted, description, WRITE_CHECK_AFTER)
            self.async_write_ha_state()

    async def _async_secure(self, charger_id: str, writer: ChargerWriter) -> None:
        """Runs when the Charger command changes (also its reason, so just
        after a car leaves) and at every check, which retries a failure."""
        try:
            if await writer.async_secure():
                self._log(charger_id, "no car connected: locked")
        except Exception:  # noqa: BLE001 -- a failing charger must not stop PwMngt
            LOGGER.warning("%s: locking %s failed", self.entity_id, charger_id, exc_info=True)

    async def _async_write(
        self,
        charger_id: str,
        writer: ChargerWriter,
        wanted: WantedCharge,
        description: str | None,
        check_after: timedelta = FOLLOW_CHECK_AFTER,
    ) -> None:
        """One write and its follow-up check. A failing write is retried
        by the check, like a charger that doesn't follow."""
        state = self._states[charger_id]
        state.written = wanted
        try:
            await writer.async_write(wanted)
        except Exception:  # noqa: BLE001 -- a failing charger must not stop PwMngt
            LOGGER.warning("%s: writing to %s failed", self.entity_id, charger_id, exc_info=True)
            state.write_failed = True
            self._log(charger_id, f"{wanted.describe()}: write failed")
        else:
            state.write_failed = False
            if description:
                self._log(charger_id, description)
        if self._attr_is_on:
            self._schedule_check(charger_id, check_after)

    @callback
    def _schedule_check(self, charger_id: str, after: timedelta = FOLLOW_CHECK_AFTER) -> None:
        state = self._states[charger_id]
        state.cancel()

        @callback
        def _check(_now) -> None:
            state.cancel_check = None
            self.hass.async_create_task(self._async_check(charger_id))

        state.cancel_check = event.async_call_later(self.hass, after, _check)

    async def _async_check(self, charger_id: str) -> None:
        """WRITE_CHECK_AFTER a write, then every FOLLOW_CHECK_AFTER: does
        the charger run what was written?
        Always schedules the next check while the switch is on."""
        async with self._lock:
            state = self._states[charger_id]
            if self._attr_is_on and self._operator_controlled(charger_id):
                self._leave_to_operator(charger_id)
                return
            writer = self._writer(charger_id)
            if not self._attr_is_on or writer is None or state.written is None:
                return
            if not state.written.charge:
                await self._async_secure(charger_id, writer)
            follows = writer.follows(state.written)
            if follows is None and not state.write_failed:
                self._schedule_check(charger_id)
                return
            if follows:
                state.resends = 0
                if state.not_following:
                    state.not_following = False
                    ir.async_delete_issue(self.hass, DOMAIN, issue_id(charger_id))
                    self._log(charger_id, f"{state.written.describe()}: the charger follows again")
                self._schedule_check(charger_id)
                self.async_write_ha_state()
                return
            if state.resends < FOLLOW_MAX_RESENDS:
                state.resends += 1
                await self._async_write(
                    charger_id,
                    writer,
                    state.written,
                    f"{state.written.describe()}: the charger doesn't follow, sent again ({state.resends})",
                )
            elif not state.not_following:
                state.not_following = True
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id(charger_id),
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_CHARGER_NOT_FOLLOWING,
                    translation_placeholders={
                        "charger": self._names.get(charger_id, charger_id),
                        "command": state.written.describe(),
                    },
                )
                self._log(charger_id, f"{state.written.describe()}: the charger doesn't follow -- Repair raised")
                # Keep looking, so the Repair goes when it follows again.
                self._schedule_check(charger_id)
            else:
                self._schedule_check(charger_id)
            self.async_write_ha_state()

    def _log(self, charger_id: str, description: str) -> None:
        """One line in the log and Home Assistant's logbook."""
        message = f"{self._names.get(charger_id, charger_id)}: {description}"
        LOGGER.info("%s: %s", self.entity_id, message)
        name = self.name if isinstance(self.name, str) else self.entity_id
        async_log_entry(self.hass, name, message, domain=DOMAIN, entity_id=self.entity_id)
