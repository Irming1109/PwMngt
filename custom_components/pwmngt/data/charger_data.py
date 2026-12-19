"""Charger data: each charger's state, power, current, km charged and
remaining, plus the phases the car charges on (issue #192).

Port of Claus's Node-RED function "Ladebokse Tilstande og data" (tab
"Ladebokse", run every 10 s by the inject "Opdater 10. sek"), from Claus's
export dated 28-10-2026 -- Claus's version is the reference.

    Node-RED sensor                     PwMngt (PwM Charger1/2)
    select.ladeboks_1_tilstand          sensor state
    sensor.ladeboks_1_effekt            sensor power
    sensor.ladeboks_1_ampere            sensor current
    sensor.ladeboks_1_km                sensor km_charged
    sensor.ladeboks_1_mangler           sensor remaining
    number.ladeboks_1_antal_faser       sensor charging_phases (measured)

Differences from Node-RED (#40):
- The charger's entities are found on its device on (platform,
  translation_key) (CHARGER_ENTITY_TRANSLATION_KEYS), not from a serial
  number or a hardcoded Wallbox entity_id.
- "Auto fra bil" (km per kWh from the car) never worked -- it read its own
  select again and ended at 5 km/kWh -- and is left out until a car
  integration can supply it.
- "Remaining" is the daily charge limit minus the km charged this session.
  Node-RED's top-up ("efterfyld") and charge period also cleared it --
  that comes with the daily charge in issue #194.
- A charge is "Active - manual" while the charger command (#194) charges
  an order or a charge started outside PwMngt, else "Active - solar";
  Node-RED told them apart by its "PV ladning aktiv" select. Node-RED's
  "Pause with >= 100 W is a manual charge" is left out: it read "Active -
  manual" for a moment whenever a charge started or stopped (status and
  power update apart), which locked the house battery (#192, #194).
- Node-RED's "Ready"/"awaiting_start" also looked at its own command
  ("Start", "Faseskift"), which PwMngt doesn't have yet (#193).
- A car just plugged in starts at 0 km: the last session's energy, which an
  Easee keeps showing until the new session reports its own, isn't
  counted again (session_kwh(), #192). Node-RED showed the last car's km.
- Km charged follows the charge between the charger's own energy reports:
  an Easee sends its session energy in steps of about 1 kWh (6 km), so an
  order for 20 km could run up to a step too long. The measured power is
  added since the last report, and each report sets the count again; it
  never goes down within a session (SessionEnergy, Claus 2026-12-17).
  Only for an Easee: a Wallbox reports in steps of 0.01 kWh, but its power
  minutes late, so it uses the Wallbox's own energy (charged_kwh()).

New -- the phases a car charges on, measured per session, since cars move
between chargers and charge on 1, 2 or 3 phases (#192): from the current
per phase when the charger has it (Easee's "current" sensor), else from
power / (230 V x the charger's current), counted only while the car draws
80-110 % of a whole number of phases -- a car slowing down near full must
not look like a 1-phase car. A reading counts once it has held for a
minute; the session's highest is the car's ceiling, kept until the car is
unplugged.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from ..const import (
    CAR_DAILY_FULL,
    CAR_DAILY_NONE,
    CHARGER_MAX_CURRENT_A,
    CHARGER_ROLE_ENABLED,
    CHARGER_ROLE_PHASE_CURRENT,
    CHARGER_ROLE_POWER,
    CHARGER_ROLE_SESSION_ENERGY,
    CHARGER_ROLE_SET_CURRENT,
    CHARGER_ROLE_STATUS,
    CHARGER_TYPE_EASEE,
    CHARGER_TYPE_NOT_INSTALLED,
    EASEE_PHASE_CURRENT_ATTRIBUTES,
)
from ..devices import charger_device_info
from ..helpers.state_helper import read_float_state
from ..properties import charger_properties
from ..properties.car_properties import DEFAULT_KM_PER_KWH
from .car_data import get_car_sessions

# Node-RED's inject "Opdater 10. sek".
UPDATE_INTERVAL = timedelta(seconds=10)
# SessionEnergy: the power is added for at most this long between two
# reads (a missed update), and at most this far ahead of the charger's own
# session energy -- an Easee reports about every 1 kWh.
MAX_ADD_GAP = timedelta(minutes=1)
MAX_ADDED_KWH = 2.0
# Node-RED holds the last state for 18 runs of a Wallbox "Disconnected"
# (a short drop-out of its cloud), i.e. 18 x 10 s.
DISCONNECTED_HOLD = timedelta(seconds=180)

STATE_NO_CAR = "No car connected"
STATE_INACTIVE = "Inactive"
STATE_PAUSED = "Paused"
STATE_ACTIVE_SOLAR = "Active - solar"
STATE_ACTIVE_MANUAL = "Active - manual"
STATE_NO_DEMAND = "No demand"
STATE_UNKNOWN = "Unknown"
STATES = [
    STATE_NO_CAR,
    STATE_INACTIVE,
    STATE_PAUSED,
    STATE_ACTIVE_SOLAR,
    STATE_ACTIVE_MANUAL,
    STATE_NO_DEMAND,
    STATE_UNKNOWN,
]

# Daily charge limit "Full" in km (Node-RED: mangler = 1000).
DAILY_FULL_KM = 1000

VOLTAGE = 230.0
# A phase carrying at least this much (A) is charging.
PHASE_ACTIVE_MIN_A = 2.0
# Power-based reading: the car must draw 80-110 % of n phases x the
# charger's current to count as n phases.
PHASE_RATIO_MIN = 0.8
PHASE_RATIO_MAX = 1.1
# A charger drawing at least this much (W) is charging -- the same limit
# as the battery lock (charger_properties.CAR_CHARGING_MIN_W).
CHARGING_MIN_W = charger_properties.CAR_CHARGING_MIN_W
# How long a phase reading must hold before it counts.
PHASE_STABLE_FOR = timedelta(minutes=1)

PHASE_SOURCE_CURRENT = "phase_current"
PHASE_SOURCE_POWER = "power"

# Status strings Node-RED's mapStatusToState() knows, Easee and Wallbox.
_STATUS_HOLD = "Disconnected"
_STATUS_NO_CAR = ("disconnected", "Ready", "Locked")
# Easee with another operator (Enkel Energi, issue #202): a car is plugged in
# and waits for the operator to start -- unknown to Node-RED.
_STATUS_INACTIVE = ("Locked, car connected", "awaiting_authorization", "de_authorizing")
_STATUS_PAUSED = ("Paused",)
_STATUS_CHARGING = ("charging", "Charging")
_STATUS_NO_DEMAND = ("completed", "Waiting for car demand")
_STATUS_AWAITING = ("awaiting_start", "ready to charge", "Ready to charge", "ready_to_charge")
# A charger whose session energy is 0 in these states (Node-RED's
# "forbrug"): Easee "disconnected", Wallbox "Locked, car connected",
# "Ready" and "Locked".
_STATUS_NO_SESSION = ("disconnected", "Locked, car connected", "Ready", "Locked")


# ---------------------------------------------------------------------------
# Pure calculations -- no Home Assistant state touched.
# ---------------------------------------------------------------------------


def map_status(
    status: str | None,
    enabled: str | None,
    power_w: float | None,
    previous: str | None,
    held_for: timedelta | None,
    manual: bool = False,
) -> str:
    """The charger's state from its own status -- Node-RED's
    mapStatusToState(); manual: the charger command charges an order or an
    outside charge (issue #194).

    held_for: how long the status has been Wallbox's "Disconnected" (a
    cloud drop-out), during which the previous state is kept."""
    if status == _STATUS_HOLD:
        if previous is not None and held_for is not None and held_for < DISCONNECTED_HOLD:
            return previous
        return STATE_UNKNOWN
    if status in _STATUS_NO_CAR:
        state = STATE_NO_CAR
    elif status in _STATUS_INACTIVE:
        state = STATE_INACTIVE
    elif status in _STATUS_PAUSED:
        state = STATE_PAUSED
    elif status in _STATUS_CHARGING:
        state = STATE_ACTIVE_MANUAL if manual else STATE_ACTIVE_SOLAR
    elif status in _STATUS_NO_DEMAND:
        state = STATE_NO_DEMAND
    elif status in _STATUS_AWAITING:
        state = STATE_PAUSED if enabled == "on" else STATE_INACTIVE
    else:
        state = STATE_UNKNOWN
    return state


def session_kwh(
    status: str | None, energy_kwh: float | None, ended_kwh: float | None = None
) -> float | None:
    """The energy this charging session has added (Node-RED's "forbrug") --
    0 while the charger shows no session.

    ended_kwh: the session energy the charger showed when the last session
    ended. An Easee keeps it until a new session reports its own (and even
    sends the last session's total as the car leaves), so a car just
    plugged in showed the last car's "1 km charged" -- in Node-RED too
    (Claus 2026-12-16). While the energy is still that value, it is 0."""
    if status in _STATUS_NO_SESSION:
        return 0.0
    if ended_kwh is not None and energy_kwh == ended_kwh:
        return 0.0
    return energy_kwh


class SessionEnergy:
    """The session energy between the charger's own reports.

    reported_kwh (session_kwh()) is the truth, but an Easee sends it in
    steps of about 1 kWh; between them the measured power is added (power
    x time -- the power last read holds until the next, as an Easee only
    sends it when it changes). A new report sets the estimate to it again.
    The estimate never goes down within a session: a report below it
    (the power added a bit too much) is held until the report catches up.
    A report that falls is a new session and starts over. At most
    MAX_ADDED_KWH ahead of the report, should the reports stop coming.

    The estimate survives a restart (restore()): an Easee doesn't send the
    session's last kWh while the car stays plugged in, so a charge that
    stopped between two reports would otherwise fall back to the last
    report -- 26 km became 20 (Claus 2026-12-17)."""

    def __init__(self) -> None:
        self._reset()
        # (reported, shown) from before a restart, until the first report.
        self._restored: tuple[float, float] | None = None

    def _reset(self) -> None:
        self.reported_kwh: float | None = None
        self.added_kwh = 0.0
        self.shown_kwh: float | None = None
        self._power_w: float | None = None
        self._at: datetime | None = None

    def restore(self, reported_kwh: float | None, shown_kwh: float | None) -> None:
        """The estimate from before a restart. Used only if the charger
        still reports the same session energy -- else a report came in
        between, or a new session began."""
        if reported_kwh is None or shown_kwh is None or shown_kwh < reported_kwh:
            return
        if self.reported_kwh is None:
            self._restored = (reported_kwh, shown_kwh)
        elif self.reported_kwh == reported_kwh and (self.shown_kwh or 0.0) < shown_kwh:
            # The first update ran before the restore.
            self.shown_kwh = shown_kwh
            self.added_kwh = min(MAX_ADDED_KWH, shown_kwh - reported_kwh)

    def update(self, reported_kwh: float | None, power_w: float | None, now: datetime) -> float | None:
        """The session energy now (kWh), or None when none is reported."""
        if reported_kwh is None:
            # Also while the charger is unknown just after a restart -- a
            # restored estimate waits for its first report.
            self._reset()
            return None
        if self.reported_kwh is None or reported_kwh < self.reported_kwh:
            # The first report, or a new session.
            self.shown_kwh = reported_kwh
            self.added_kwh = 0.0
            restored, self._restored = self._restored, None
            if self.reported_kwh is None and restored is not None and restored[0] == reported_kwh:
                self.shown_kwh = restored[1]
                self.added_kwh = min(MAX_ADDED_KWH, restored[1] - reported_kwh)
        elif reported_kwh != self.reported_kwh:
            self.added_kwh = 0.0
        elif self._at is not None and self._power_w:
            seconds = min((now - self._at).total_seconds(), MAX_ADD_GAP.total_seconds())
            if seconds > 0:
                self.added_kwh = min(MAX_ADDED_KWH, self.added_kwh + self._power_w * seconds / 3_600_000)
        self.reported_kwh = reported_kwh
        self._power_w = power_w if power_w and power_w > 0 else None
        self._at = now
        self.shown_kwh = max(self.shown_kwh or 0.0, reported_kwh + self.added_kwh)
        return self.shown_kwh


def charged_kwh(
    charger_type: str | None,
    session_energy: SessionEnergy,
    reported_kwh: float | None,
    power_w: float | None,
    now: datetime,
) -> float | None:
    """The session energy to show: estimated between an Easee's coarse
    reports, else the charger's own. A Wallbox kept reporting 10.4 kW for
    1.5 minutes after the car had stopped, so the estimate showed 0.42 kWh
    where 0.23 was charged (Kasper's 2026-12-18)."""
    if charger_type != CHARGER_TYPE_EASEE:
        return reported_kwh
    return session_energy.update(reported_kwh, power_w, now)


def km_charged(energy_kwh: float | None, km_per_kwh: float | None) -> int | None:
    """km charged this session: energy x km per kWh."""
    if energy_kwh is None or km_per_kwh is None:
        return None
    return round(energy_kwh * km_per_kwh)


def remaining_km(daily_limit: str | None, km: int | None) -> int:
    """km left to the daily charge limit (Node-RED's "mangler"): 0 for
    "none", DAILY_FULL_KM for "full", else the limit minus km, never below
    0."""
    if daily_limit in (None, CAR_DAILY_NONE):
        return 0
    if daily_limit == CAR_DAILY_FULL:
        return DAILY_FULL_KM
    try:
        limit = float(daily_limit)
    except ValueError:
        return 0
    return max(0, round(limit - (km or 0)))


def phases_from_current(phase_currents: list[float]) -> int | None:
    """Phases carrying at least PHASE_ACTIVE_MIN_A, or None for none."""
    count = sum(1 for current in phase_currents if current >= PHASE_ACTIVE_MIN_A)
    return count or None


def phases_from_power(power_w: float | None, set_current_a: float | None) -> int | None:
    """Phases from power / (230 V x the charger's current): n when the car
    draws PHASE_RATIO_MIN-PHASE_RATIO_MAX of n phases, else None (e.g. a
    car slowing down near full)."""
    if power_w is None or not set_current_a or power_w < CHARGING_MIN_W:
        return None
    ratio = power_w / (VOLTAGE * set_current_a)
    for phases in (1, 2, 3):
        if phases * PHASE_RATIO_MIN <= ratio <= phases * PHASE_RATIO_MAX:
            return phases
    return None


@dataclass
class PhaseSession:
    """The phases measured during one car's session at a charger."""

    phases: int | None = None
    car_phases: int | None = None
    source: str | None = None
    candidate: int | None = None
    candidate_since: datetime | None = None

    def update(self, reading: int | None, source: str | None, now: datetime) -> None:
        """Take a new reading: it counts as phases once it has held for
        PHASE_STABLE_FOR; the session's highest is car_phases."""
        if reading is None:
            self.phases = None
            self.candidate = None
            self.candidate_since = None
            return
        if reading != self.candidate:
            self.candidate = reading
            self.candidate_since = now
        if now - self.candidate_since >= PHASE_STABLE_FOR:
            self.phases = reading
            self.source = source
            self.car_phases = max(self.car_phases or 0, reading)


@dataclass
class ChargerData:
    """One charger's figures, for its sensors."""

    state: str | None = None
    power_w: float | None = None
    current_a: float | None = None
    # Issue #212: when the power and the set current last changed. Not
    # when they were last reported: the Wallbox integration writes the same
    # old value again on every poll.
    power_at: datetime | None = None
    current_at: datetime | None = None
    km: int | None = None
    remaining: int | None = None
    session_kwh: float | None = None
    # The charger's own session energy (session_kwh is it plus the power
    # since its last report -- SessionEnergy).
    reported_session_kwh: float | None = None
    phase_session: PhaseSession = field(default_factory=PhaseSession)
    # Issue #196: the current on each of the charger's phases (P1-P3) --
    # Easee's own per phase, else the power on the phases it charges on.
    phase_currents: tuple[float, float, float] | None = None


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


class ChargerTracker:
    """Reads one charger every UPDATE_INTERVAL and tells its sensors."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, charger_id: str) -> None:
        self.hass = hass
        self.entry = entry
        self.charger_id = charger_id
        self.data = ChargerData()
        # Set by the charger command (data/charger_command.py, issue #194).
        self.manual = False
        self._listeners: list[Callable[[], None]] = []
        self._hold_since: datetime | None = None
        # The session energy left over from the last session -- see
        # session_kwh(). Not kept over a restart.
        self._ended_kwh: float | None = None
        # Not kept over a restart: it starts again from the charger's report.
        self._session_energy = SessionEnergy()
        self._unsub: CALLBACK_TYPE | None = None

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener after every update; starts the tracker with the
        first listener. Returns the remove callback."""
        self._listeners.append(listener)
        if self._unsub is None:
            self._unsub = async_track_time_interval(self.hass, self._async_update, UPDATE_INTERVAL)
            self.hass.async_create_task(self._async_update())

        @callback
        def _remove() -> None:
            self._listeners.remove(listener)
            if not self._listeners and self._unsub is not None:
                self._unsub()
                self._unsub = None

        return _remove

    @callback
    def set_manual(self, manual: bool) -> None:
        """Called by the charger command after each run. A charge it now
        calls manual (or no longer) reads so at once, not first at the
        next update -- the house battery follows the State."""
        if manual == self.manual:
            return
        self.manual = manual
        state = self.data.state
        if state not in (STATE_ACTIVE_SOLAR, STATE_ACTIVE_MANUAL):
            return
        self.data.state = STATE_ACTIVE_MANUAL if manual else STATE_ACTIVE_SOLAR
        for listener in list(self._listeners):
            listener()

    @callback
    def restore_session_energy(self, reported_kwh: float | None, shown_kwh: float | None) -> None:
        """km charged from before a restart (SessionEnergy.restore())."""
        self._session_energy.restore(reported_kwh, shown_kwh)

    @callback
    def restore_car_phases(self, car_phases: int | None) -> None:
        """The car's ceiling from before a restart -- kept if the car is
        still plugged in (the next update clears it otherwise)."""
        if car_phases in (1, 2, 3) and self.data.phase_session.car_phases is None:
            self.data.phase_session.car_phases = car_phases

    async def _async_update(self, _now: datetime | None = None) -> None:
        self._update()
        for listener in list(self._listeners):
            listener()

    def _update(self) -> None:
        hass = self.hass
        data = self.data
        charger_type = charger_properties.charger_type(hass, self.entry, self.charger_id)
        if charger_type in (None, CHARGER_TYPE_NOT_INSTALLED):
            self.data = ChargerData()
            return
        entities = charger_properties.charger_entities(hass, self.entry, self.charger_id)
        ids = entities.entity_ids
        now = dt_util.utcnow()

        status_state = hass.states.get(ids.get(CHARGER_ROLE_STATUS, ""))
        status = status_state.state if status_state is not None else None
        enabled_state = hass.states.get(ids.get(CHARGER_ROLE_ENABLED, ""))
        power_state = hass.states.get(ids.get(CHARGER_ROLE_POWER, ""))
        power_w = _power_w(power_state)
        if power_w is None and CHARGER_ROLE_POWER not in ids:
            # Charger type "Other" (issue #89): the meter's own power sensor.
            power_w = _power_w(_other_power_state(hass, self.entry, self.charger_id))
        current_state = hass.states.get(ids.get(CHARGER_ROLE_SET_CURRENT, ""))
        current_a = read_float_state(current_state)
        if current_a is not None:
            # Easee's set current is the circuit's dynamic limit, which
            # Node-RED sets; left alone it is the circuit's own limit (40 A),
            # while the charger never gives more than 16 A.
            current_a = min(current_a, CHARGER_MAX_CURRENT_A)

        if status == _STATUS_HOLD:
            self._hold_since = self._hold_since or now
        else:
            self._hold_since = None
        held_for = now - self._hold_since if self._hold_since is not None else None
        data.state = (
            map_status(
                status,
                enabled_state.state if enabled_state is not None else None,
                power_w,
                data.state,
                held_for,
                self.manual,
            )
            if status_state is not None
            else None
        )
        data.power_w = power_w
        data.current_a = current_a
        data.power_at = power_state.last_changed if power_state is not None else None
        data.current_at = current_state.last_changed if current_state is not None else None

        energy = _energy_kwh(hass.states.get(ids.get(CHARGER_ROLE_SESSION_ENERGY, "")))
        if energy is not None:
            if status in _STATUS_NO_SESSION:
                self._ended_kwh = energy
            elif energy != self._ended_kwh:
                # The new session's own energy has arrived.
                self._ended_kwh = None
        reported = session_kwh(status, energy, self._ended_kwh) if status_state is not None else None
        data.reported_session_kwh = reported
        data.session_kwh = charged_kwh(charger_type, self._session_energy, reported, power_w, now)
        # Issue #206: km per kWh and the daily limit are the car's.
        car = get_car_sessions(self.entry.entry_id).current_car(self.entry, self.charger_id)
        data.km = km_charged(data.session_kwh, car.km_per_kwh if car else DEFAULT_KM_PER_KWH)
        data.remaining = remaining_km(car.daily_limit if car else None, data.km)

        easee_currents = self._easee_phase_currents(ids)
        data.phase_currents = self._phase_currents(easee_currents, power_w, data.phase_session.phases)
        if data.state == STATE_NO_CAR:
            data.phase_session = PhaseSession()
            return
        reading, source = self._phase_reading(easee_currents, power_w, current_a)
        data.phase_session.update(reading, source, now)

    def _easee_phase_currents(self, ids: dict[str, str]) -> tuple[float, float, float] | None:
        current_state = self.hass.states.get(ids.get(CHARGER_ROLE_PHASE_CURRENT, ""))
        if current_state is None or current_state.state in ("unknown", "unavailable"):
            return None
        currents = [_float(current_state.attributes.get(name)) for name in EASEE_PHASE_CURRENT_ATTRIBUTES]
        if any(value is None for value in currents):
            return None
        return tuple(currents)

    @staticmethod
    def _phase_currents(
        easee_currents: tuple[float, float, float] | None, power_w: float | None, phases: int | None
    ) -> tuple[float, float, float] | None:
        """Issue #196: the charger's current per phase, for learning which
        house phase it is on. Without Easee's own, the power is put on P1
        (or spread over three phases when the session measured three)."""
        if easee_currents is not None:
            return easee_currents
        if power_w is None:
            return None
        if phases == 3:
            return (power_w / 3 / 230,) * 3
        return (max(power_w, 0.0) / 230, 0.0, 0.0)

    def _phase_reading(
        self,
        easee_currents: tuple[float, float, float] | None,
        power_w: float | None,
        current_a: float | None,
    ) -> tuple[int | None, str | None]:
        """The phases the car draws right now, and from what."""
        if power_w is None or power_w < CHARGING_MIN_W:
            return None, None
        if easee_currents is not None:
            return phases_from_current(list(easee_currents)), PHASE_SOURCE_CURRENT
        return phases_from_power(power_w, current_a), PHASE_SOURCE_POWER


def _other_power_state(hass: HomeAssistant, entry: ConfigEntry, charger_id: str):
    for source_charger_id, source in charger_properties.consumption_sources(hass, entry):
        if source_charger_id == charger_id:
            power_entity_id = charger_properties.charger_power_entity_id(hass, source)
            return hass.states.get(power_entity_id) if power_entity_id else None
    return None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _power_w(state) -> float | None:
    """A power sensor's value in W (Easee and Wallbox report kW)."""
    value = read_float_state(state)
    if value is None:
        return None
    return value * 1000 if state.attributes.get("unit_of_measurement") == "kW" else value


def _energy_kwh(state) -> float | None:
    """An energy sensor's value in kWh."""
    value = read_float_state(state)
    if value is None:
        return None
    return value / 1000 if state.attributes.get("unit_of_measurement") == "Wh" else value


# ---------------------------------------------------------------------------
# Sensors (PwM Charger1/2).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ChargerDataSensorDescription(SensorEntityDescription):
    """A charger sensor's value (and attributes) from ChargerData."""

    value_fn: Callable[[ChargerData], object]
    attributes_fn: Callable[[ChargerData], dict] | None = None


PwM_CHARGER_DATA_SENSORS: list[ChargerDataSensorDescription] = [
    # Old key="ladeboks_1_tilstand" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 tilstand" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="state",
        name="State",
        icon="mdi:information-outline",
        device_class=SensorDeviceClass.ENUM,
        options=STATES,
        value_fn=lambda data: data.state,
    ),
    # Old key="ladeboks_1_effekt" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 effekt" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="power",
        name="Power",
        icon="mdi:flash",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="W",
        suggested_display_precision=0,
        value_fn=lambda data: data.power_w,
    ),
    # Old key="ladeboks_1_ampere" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 ampere" (Ladeboks 2 ... equivalent for Charger2)
    # The current the charger is set to (Easee's dynamic circuit limit,
    # Wallbox's max charging current), as in Node-RED.
    ChargerDataSensorDescription(
        key="current",
        name="Current",
        icon="mdi:current-ac",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="A",
        value_fn=lambda data: data.current_a,
    ),
    # Old key="ladeboks_1_km" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 km" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="km_charged",
        name="Km charged",
        icon="mdi:map-marker-distance",
        native_unit_of_measurement="km",
        value_fn=lambda data: data.km,
        attributes_fn=lambda data: {
            "session_energy_kwh": None if data.session_kwh is None else round(data.session_kwh, 3),
            "reported_session_energy_kwh": data.reported_session_kwh,
        },
    ),
    # Old key="ladeboks_1_mangler" (ladeboks_2_... equivalent for Charger2)
    # Old name="Ladeboks 1 mangler" (Ladeboks 2 ... equivalent for Charger2)
    ChargerDataSensorDescription(
        key="remaining",
        name="Remaining",
        icon="mdi:progress-question",
        native_unit_of_measurement="km",
        value_fn=lambda data: data.remaining,
    ),
    # Old key="ladeboks_1_antal_faser" (number, ladeboks_2_... for Charger2)
    # Issue #192: measured, not set -- None while not charging.
    ChargerDataSensorDescription(
        key="charging_phases",
        name="Charging phases",
        icon="mdi:sine-wave",
        value_fn=lambda data: data.phase_session.phases,
        attributes_fn=lambda data: {
            "car_phases": data.phase_session.car_phases,
            "source": data.phase_session.source,
        },
    ),
]


class PwMngtChargerDataSensor(RestoreEntity, SensorEntity):
    """One of a charger's PwM_CHARGER_DATA_SENSORS."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        description: ChargerDataSensorDescription,
        entry: ConfigEntry,
        charger: dict,
        tracker: ChargerTracker,
    ) -> None:
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{charger['id']}_{description.key}"
        self._attr_device_info = charger_device_info(entry, charger)
        self._tracker = tracker

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.entity_description.key == "charging_phases":
            # The car's ceiling survives a restart while it stays plugged in.
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._tracker.restore_car_phases(last_state.attributes.get("car_phases"))
        if self.entity_description.key == "km_charged":
            # The estimate between the charger's energy reports (SessionEnergy).
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._tracker.restore_session_energy(
                    _float(last_state.attributes.get("reported_session_energy_kwh")),
                    _float(last_state.attributes.get("session_energy_kwh")),
                )
        self.async_on_remove(self._tracker.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        data = self._tracker.data
        self._attr_native_value = self.entity_description.value_fn(data)
        attributes_fn = self.entity_description.attributes_fn
        self._attr_extra_state_attributes = attributes_fn(data) if attributes_fn else None
        self.async_write_ha_state()


def charger_data_entities(
    entry: ConfigEntry, charger: dict, tracker: ChargerTracker
) -> list[PwMngtChargerDataSensor]:
    """The charger's sensors, sharing one ChargerTracker (also read by the
    charger command, data/charger_command.py)."""
    return [
        PwMngtChargerDataSensor(description, entry, charger, tracker)
        for description in PwM_CHARGER_DATA_SENSORS
    ]
