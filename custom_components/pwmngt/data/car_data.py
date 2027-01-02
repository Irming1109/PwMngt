"""Which car is plugged in to each charger, and what the car itself says
(issue #206).

Port of the car part of Claus's Node-RED tab "Ladebokse" (export
30-10-2026): "Update (minut)" (the age of the car's data) and the
kia_uvo.force_update request in "Beregninger på nat ladning" -- there only
for one car and only with "minimum rækkeevne" picked.

    Node-RED sensor                     PwMngt (the car's device)
    sensor.niro_last_updated_at         the car's "Last updated" field
    "Update (minut)"                    sensor data_updated
    kia_uvo.force_update                the car's "Request new data" field

Rules (Claus 2026-12-18):
- A charger's standard car is taken to be the one plugged in. Another car,
  or "Guest car", is only picked by hand, and unplugging goes back to the
  standard car.
- A car is at one charger at a time (Claus 2026-12-20): two chargers with
  a car plugged in never have the same car. The one picked by hand keeps
  it -- else the one it was plugged in to first -- and the other changes
  to the car the first one had before, else a car at no charger, else
  "Guest car" (resolve_shared_cars()).
- The car's battery percent or range counts when it is from after the car
  was plugged in; what the charger has delivered since the car measured it
  is added, so the car needn't be asked again. Anything older is "not known" -- the car is
  then treated like one PwMngt can't read.
- A car with "Request new data" is asked when it is plugged in, and again
  before the night when the answer is missing: at most every 15 minutes
  (as Node-RED) and 3 times per plug-in, since it wakes the car and some
  brands have a daily limit.
- For a car PwMngt can't read, the user may state its percent or km (issue
  #198). It counts like the car's own data until the car is unplugged; stated
  before the car is plugged in, it counts from when it is. Unplugging a car
  with a "Charge tonight" to "Full" keeps the last figure for that order
  (data/car_orders.py, stated_carried).
- A full charge shows what the car's displayed km are worth
  (learned_range_km_per_kwh()).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from ..const import CAR_GUEST, CAR_KM_PER_KWH, CAR_STATE_UNIT, CAR_UNIT_KM, CAR_UNIT_PERCENT, DOMAIN
from ..devices import car_device_info
from ..helpers.entity_registry_helper import is_own_entity
from ..helpers.state_helper import read_float_state
from ..properties.car_properties import (
    Car,
    async_update_car,
    car_by_id,
    cars,
    km_per_kwh_from,
    standard_car,
)

REQUEST_EVERY = timedelta(minutes=15)
REQUESTS_MAX = 3
# When the night is about to be planned: a missing answer is asked for
# again from 23:30 until 06.
NIGHT_REQUEST_FROM = (23, 30)
NIGHT_REQUEST_TO_HOUR = 6
# A car's own time is often without seconds, so data from the minute it
# was plugged in still counts as after it.
DATA_TIME_MARGIN = timedelta(minutes=1)
# The part of the charger's kWh that ends in the car's battery.
CHARGE_EFFICIENCY = 0.9
# A car's data can arrive long after the car measured it (Kia: up to half an
# hour), so the session's kWh are kept in these steps for this long.
_KWH_LOG_STEP = 0.25
_KWH_LOG_FOR = timedelta(hours=2)
# From here the card says the figures are worked out, not the car's own.
ESTIMATED_MIN_KWH = 0.5
KM_PER_MILE = 1.609344
# A stated battery waits this long for the car to be plugged in.
STATED_FOR = timedelta(hours=24)
# A full charge only corrects the car's km when it was large enough, began
# with enough on the car, and gives a likely figure (x the car's km per kWh).
_LEARN_MIN_KWH = 5.0
_LEARN_MIN_SHARE = 0.1
_LEARN_RANGE = (0.5, 1.6)

# Refresh entity domain -> the service that triggers it.
_REFRESH_SERVICES = {"button": "press", "input_button": "press", "script": "turn_on"}


def signal_cars(entry_id: str) -> str:
    """Something about a charger's car changed -- its select and the cars'
    sensors read it again."""
    return f"{DOMAIN}_{entry_id}_cars"


@dataclass
class CarSession:
    """A charger's car from plug-in to unplug -- kept over a restart."""

    # The car picked by hand: a car id, CAR_GUEST, or None: the standard
    # car. A pick made before the car is plugged in waits for it.
    pick: str | None = None
    connected_since: datetime | None = None
    # The time of the car's newest data from this session, and the
    # session's kWh when the car measured it.
    data_at: datetime | None = None
    base_kwh: float = 0.0
    # The figure it gave (percent, else km).
    data_figure: float | None = None
    requests: int = 0
    last_request_at: datetime | None = None
    # Issue #198: what the user says is on a car PwMngt can't read.
    stated_soc: float | None = None
    stated_km: float | None = None
    stated_at: datetime | None = None
    # It is from before the car was unplugged, kept with its order (#217).
    stated_carried: bool = False
    # The session's kWh lately, as [timestamp, kWh], oldest first.
    kwh_log: list[list[float]] = field(default_factory=list)


@dataclass(frozen=True)
class CarReading:
    """What the car's own entities say right now."""

    soc: float | None = None
    range_km: float | None = None
    updated_at: datetime | None = None
    # Whether updated_at is the car's own time ("Last updated").
    own_time: bool = True

    @property
    def figure(self) -> float | None:
        return self.soc if self.soc is not None else self.range_km


@dataclass(frozen=True)
class CarState:
    """The car's battery now -- known only with data from this session."""

    known: bool = False
    # The charge since the car's own data is worked out and added.
    estimated: bool = False
    # Stated as 0: most likely not filled in, so the car is planned as empty
    # but its figures aren't shown as its own (Claus 2027-01-02).
    assumed_empty: bool = False
    soc: float | None = None
    range_km: float | None = None
    updated_at: datetime | None = None


def session_to_dict(session: CarSession) -> dict:
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in asdict(session).items()
    }


def session_from_dict(data: dict | None) -> CarSession:
    session = CarSession()
    if not isinstance(data, dict):
        return session
    for item in fields(CarSession):
        if item.name not in data:
            continue
        value = data[item.name]
        if item.name in ("connected_since", "data_at", "last_request_at", "stated_at"):
            value = dt_util.parse_datetime(value) if isinstance(value, str) else None
        setattr(session, item.name, value)
    return session


def log_kwh(session: CarSession, session_kwh: float | None, now: datetime) -> None:
    """Remember what the charger has delivered by now, for kwh_at()."""
    if session_kwh is None:
        return
    log = session.kwh_log
    if log and session_kwh < log[-1][1]:
        # The charger counts from the start again.
        log.clear()
    if not log or session_kwh - log[-1][1] >= _KWH_LOG_STEP:
        log.append([now.timestamp(), session_kwh])
    oldest = (now - _KWH_LOG_FOR).timestamp()
    # The last one before the window still tells what it was at its start.
    while len(log) > 1 and log[1][0] <= oldest:
        log.pop(0)


def kwh_at(session: CarSession, when: datetime) -> float | None:
    """What the charger had delivered at a time -- the oldest known for a
    time before the log. None without a log."""
    log = session.kwh_log
    if not log:
        return None
    before = [kwh for at, kwh in log if at <= when.timestamp()]
    return before[-1] if before else log[0][1]


def update_session(
    session: CarSession, connected: bool | None, reading: CarReading, session_kwh: float | None, now: datetime
) -> None:
    """One look at the charger: connected is None while it can't be read."""
    if connected is None:
        return
    if not connected:
        if session.connected_since is not None:
            # Unplugged: back to the standard car.
            change_car(session, None)
            session.connected_since = None
            session.kwh_log = []
        return
    if session.connected_since is None:
        session.connected_since = now
    log_kwh(session, session_kwh, now)
    if (
        reading.updated_at is not None
        and reading.updated_at >= session.connected_since - DATA_TIME_MARGIN
        and reading.updated_at != session.data_at
    ):
        # Without the car's own time, the same figure reported again is
        # most likely the old one: what was charged since still counts.
        same = not reading.own_time and session.data_at is not None and reading.figure == session.data_figure
        session.data_at = reading.updated_at
        if not same:
            # Only the car's own time says when it was measured.
            measured = kwh_at(session, reading.updated_at) if reading.own_time else None
            session.base_kwh = (session_kwh or 0.0) if measured is None else measured
            session.data_figure = reading.figure


def change_car(session: CarSession, pick: str | None) -> None:
    """Another car is picked: what was read and asked was the old one's."""
    session.pick = pick
    session.data_at = None
    session.base_kwh = 0.0
    session.data_figure = None
    session.requests = 0
    session.last_request_at = None
    session.stated_soc = None
    session.stated_km = None
    session.stated_at = None
    session.stated_carried = False


def state_car(session: CarSession, soc: float | None, km: float | None, now: datetime) -> None:
    """Issue #198: the user says what is on the car now."""
    session.stated_soc = soc
    session.stated_km = None if soc is not None else km
    session.stated_at = now
    session.stated_carried = False


def follow_stated(session: CarSession, connected: bool | None, now: datetime) -> None:
    """Before update_session(): a battery stated before the car was plugged
    in counts from now, when it is -- or is dropped when it never comes."""
    if session.stated_at is None or session.connected_since is not None:
        return
    if connected:
        session.stated_at = now
    elif now - session.stated_at > STATED_FOR:
        session.stated_soc = session.stated_km = session.stated_at = None


def learned_range_km_per_kwh(car: Car, session: CarSession, session_kwh: float | None) -> float | None:
    """Issue #198: the car has just become full, so what was on it when it
    showed its km is its full charge minus what was delivered since. The km
    shown per kWh of that -- None when it can't be trusted, or the car gives
    percent."""
    in_km = car.soc_entity is None if car.intelligent else session.stated_km is not None
    if not in_km or session.data_at is None or not session.data_figure or not car.battery_kwh:
        return None
    delivered = ((session_kwh or 0.0) - session.base_kwh) * CHARGE_EFFICIENCY
    before = car.battery_kwh * car.charge_limit / 100 - delivered
    if delivered < _LEARN_MIN_KWH or before < car.battery_kwh * _LEARN_MIN_SHARE:
        return None
    learned = session.data_figure / before
    low, high = (limit * car.km_per_kwh for limit in _LEARN_RANGE)
    return round(learned, 2) if low <= learned <= high else None


def car_state(car: Car, session: CarSession, reading: CarReading, session_kwh: float | None) -> CarState:
    """The car's percent and km now: its own figures, the one it doesn't
    give worked out from the other, plus what was charged since."""
    soc, range_km = reading.soc, reading.range_km
    # The car's displayed km follow driving and temperature: a full charge
    # has shown what they are worth.
    km_per_kwh = car.km_per_kwh
    if soc is None and car.range_km_per_kwh:
        km_per_kwh = car.range_km_per_kwh
    full_km = car.battery_kwh * km_per_kwh if car.battery_kwh else None
    if soc is None and range_km is not None and full_km:
        soc = range_km / full_km * 100
    if range_km is None and soc is not None and full_km:
        range_km = full_km * soc / 100
    if soc is None and range_km is None:
        return CarState(updated_at=reading.updated_at)
    known = (
        session.connected_since is not None
        and session.data_at is not None
        and session.data_at == reading.updated_at
    )
    if known:
        delivered = max(0.0, (session_kwh or 0.0) - session.base_kwh) * CHARGE_EFFICIENCY
        if soc is not None and car.battery_kwh:
            # No more than there is room for -- the km follow the percent.
            delivered = min(delivered, max(0.0, 100 - soc) / 100 * car.battery_kwh)
            soc += delivered / car.battery_kwh * 100
        if range_km is not None:
            range_km += delivered * km_per_kwh
    return CarState(
        known=known,
        estimated=known and delivered >= ESTIMATED_MIN_KWH,
        assumed_empty=not car.intelligent and reading.figure == 0,
        soc=None if soc is None else min(100.0, max(0.0, soc)),
        range_km=range_km,
        updated_at=reading.updated_at,
    )


def may_request(car: Car, session: CarSession, now: datetime) -> bool:
    """Whether the car's limits allow asking it now."""
    if car.refresh_entity is None or not car.intelligent or session.connected_since is None:
        return False
    if session.requests >= REQUESTS_MAX:
        return False
    return session.last_request_at is None or now - session.last_request_at >= REQUEST_EVERY


def should_request(car: Car, session: CarSession, known: bool, now: datetime) -> bool:
    """Whether to ask the car for new data now. now is local time."""
    if known or not may_request(car, session, now):
        return False
    if session.last_request_at is None:
        return True
    return (now.hour, now.minute) >= NIGHT_REQUEST_FROM or now.hour < NIGHT_REQUEST_TO_HOUR


# ---------------------------------------------------------------------------
# Home Assistant wiring.
# ---------------------------------------------------------------------------


def read_car(hass: HomeAssistant, car: Car) -> CarReading:
    """The car's own entities. Percent wins over range when both are
    picked. Without "Last updated", the time Home Assistant last got the
    figure is used -- less certain: a car integration may report an old
    figure again. One of PwMngt's own sensors is never read: the charged
    kWh would be added to its own result again and again."""
    soc_state, range_state = (
        hass.states.get(entity_id) if entity_id and not is_own_entity(hass, entity_id) else None
        for entity_id in (car.soc_entity, car.range_entity)
    )
    soc = read_float_state(soc_state)
    if soc is not None and not 0 <= soc <= 100:
        soc = None
    range_km = read_float_state(range_state)
    if range_km is not None and range_state.attributes.get("unit_of_measurement") == "mi":
        range_km *= KM_PER_MILE
    if car.data_updated_entity:
        updated_at = _time(hass.states.get(car.data_updated_entity))
    else:
        source = soc_state if soc is not None else range_state if range_km is not None else None
        updated_at = source.last_reported if source is not None else None
    return CarReading(soc, range_km, updated_at, own_time=bool(car.data_updated_entity))


def _read(hass: HomeAssistant, car: Car, session: CarSession) -> CarReading:
    """The car's own figures, or what the user stated for a car that has none."""
    if car.intelligent:
        return read_car(hass, car)
    return CarReading(session.stated_soc, session.stated_km, session.stated_at)


def _time(state) -> datetime | None:
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    parsed = dt_util.parse_datetime(state.state)
    # A time without a time zone is taken as local time.
    return None if parsed is None else dt_util.as_local(parsed)


class CarSessions:
    """Each charger's car session, shared by the charger command (which
    runs it), the chargers' car selects and the cars' sensors."""

    def __init__(self) -> None:
        self.sessions: dict[str, CarSession] = {}
        self.states: dict[str, CarState] = {}
        # Whether each charger is charging now -- the card warns before
        # a car it charges is moved to the other charger.
        self.charging: dict[str, bool] = {}

    def session(self, charger_id: str) -> CarSession:
        return self.sessions.setdefault(charger_id, CarSession())

    def current_car(self, entry: ConfigEntry, charger_id: str) -> Car | None:
        """The car taken to be plugged in, None for a guest car. A picked
        car that has been deleted falls back to the standard car."""
        pick = self.session(charger_id).pick
        if pick == CAR_GUEST:
            return None
        return car_by_id(entry, pick) or standard_car(entry, charger_id)

    def connected(self) -> list[str]:
        return [cid for cid, session in self.sessions.items() if session.connected_since is not None]

    def resolve_shared_cars(
        self, entry: ConfigEntry, keep: str | None = None, preferred: str | None = None
    ) -> list[tuple[str, Car | None]]:
        """Two chargers with a car plugged in never have the same car.
        keep: the charger a car was just picked on -- it keeps it, and the
        other charger gets preferred (the car keep had before), else a car
        at no charger, else the guest car. Returns the chargers changed and
        their new car."""
        changed: list[tuple[str, Car | None]] = []

        def rank(charger_id: str) -> tuple:
            # Only chargers with a car plugged in: connected_since is set.
            session = self.sessions[charger_id]
            return (charger_id != keep, session.pick is None, session.connected_since.timestamp(), charger_id)

        owners: set[str] = set()
        connected = sorted(self.connected(), key=rank)
        for charger_id in connected:
            car = self.current_car(entry, charger_id)
            if car is None:
                continue
            if car.car_id not in owners:
                owners.add(car.car_id)
                continue
            used = {
                other.car_id
                for cid in connected
                if cid != charger_id and (other := self.current_car(entry, cid)) is not None
            }
            ids = [c.car_id for c in cars(entry) if c.car_id not in used]
            pick = preferred if preferred in ids else next(iter(ids), CAR_GUEST)
            change_car(self.session(charger_id), pick)
            new = self.current_car(entry, charger_id)
            if new is not None:
                owners.add(new.car_id)
            changed.append((charger_id, new))
        return changed

    def elsewhere(self, entry: ConfigEntry, charger_id: str) -> dict[str, dict]:
        """The cars plugged in to the other chargers, by name."""
        found: dict[str, dict] = {}
        for cid in self.connected():
            car = self.current_car(entry, cid) if cid != charger_id else None
            if car is not None:
                found[car.name] = {"charger_id": cid, "charging": self.charging.get(cid, False)}
        return found

    def state_of(self, entry: ConfigEntry, car_id: str) -> CarState | None:
        """A car's state at the charger it is plugged in to, if any."""
        for charger_id, session in self.sessions.items():
            if session.connected_since is None:
                continue
            car = self.current_car(entry, charger_id)
            if car is not None and car.car_id == car_id:
                return self.states.get(charger_id)
        return None

    def update(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        charger_id: str,
        connected: bool | None,
        session_kwh: float | None,
        now: datetime,
        charging: bool = False,
    ) -> Car | None:
        """One run for a charger; returns the car to ask for new data."""
        self.charging[charger_id] = bool(connected and charging)
        session = self.session(charger_id)
        car = self.current_car(entry, charger_id)
        follow_stated(session, connected, now)
        reading = _read(hass, car, session) if car is not None else CarReading()
        update_session(session, connected, reading, session_kwh, now)
        # Unplugging may have gone back to the standard car.
        after = self.current_car(entry, charger_id)
        if after != car:
            car = after
            reading = _read(hass, car, session) if car is not None else CarReading()
        if car is None:
            self.states[charger_id] = CarState()
            return None
        state = car_state(car, session, reading, session_kwh)
        self.states[charger_id] = state
        return car if connected and should_request(car, session, state.known, now) else None


@callback
def async_state_car(
    hass: HomeAssistant, entry: ConfigEntry, charger_id: str, soc: float | None, km: float | None
) -> None:
    """Issue #198: what is on the car at a charger, stated on the card. The
    unit is remembered on the car. A car PwMngt reads itself isn't stated."""
    sessions = get_car_sessions(entry.entry_id)
    car = sessions.current_car(entry, charger_id)
    if car is None or car.intelligent:
        return
    state_car(sessions.session(charger_id), soc, km, dt_util.now())
    async_update_car(
        hass, entry, car.car_id, {CAR_STATE_UNIT: CAR_UNIT_PERCENT if soc is not None else CAR_UNIT_KM}
    )


# Issue #211: a car's km/kWh follows its efficiency sensor in steps of at
# least this much -- each write is a change of the config entry.
_EFFICIENCY_STEP = 0.1


@callback
def async_follow_car_efficiency(hass: HomeAssistant, entry: ConfigEntry) -> Callable[[], None]:
    """Issue #211: keep each car's km/kWh from its own efficiency sensor.
    Only a valid value is written (km_per_kwh_from()), so a car that is
    offline keeps its last one. Which cars have a sensor is fixed until
    the next reload (car_properties.structure() holds it)."""
    by_entity = {car.efficiency_entity: car.car_id for car in cars(entry) if car.efficiency_entity}

    @callback
    def _take(entity_id: str) -> None:
        car = car_by_id(entry, by_entity.get(entity_id))
        state = hass.states.get(entity_id)
        if car is None or state is None:
            return
        km_per_kwh = km_per_kwh_from(read_float_state(state), state.attributes.get("unit_of_measurement"))
        if km_per_kwh is not None and abs(km_per_kwh - car.km_per_kwh) >= _EFFICIENCY_STEP - 1e-9:
            async_update_car(hass, entry, car.car_id, {CAR_KM_PER_KWH: km_per_kwh})

    @callback
    def _handle(event) -> None:
        _take(event.data["entity_id"])

    if not by_entity:
        return lambda: None
    for entity_id in by_entity:
        _take(entity_id)
    return async_track_state_change_event(hass, list(by_entity), _handle)


_SESSIONS: dict[str, CarSessions] = {}


def get_car_sessions(entry_id: str) -> CarSessions:
    if entry_id not in _SESSIONS:
        _SESSIONS[entry_id] = CarSessions()
    return _SESSIONS[entry_id]


async def async_request_data(hass: HomeAssistant, car: Car, session: CarSession, now: datetime) -> bool:
    """Press the car's "Request new data". False when it can't be pressed
    now (its integration is loading) -- that doesn't count as a request."""
    entity_id = car.refresh_entity or ""
    domain = entity_id.split(".")[0]
    service = _REFRESH_SERVICES.get(domain)
    state = hass.states.get(entity_id)
    if service is None or state is None or state.state == STATE_UNAVAILABLE:
        return False
    session.requests += 1
    session.last_request_at = now
    await hass.services.async_call(domain, service, {"entity_id": entity_id}, blocking=False)
    return True


class PwMngtCarSensor(SensorEntity):
    """One of a car's own figures on its device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, car: Car, key: str, name: str, icon: str) -> None:
        self._attr_translation_key = key
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_{car.car_id}_{key}"
        self._attr_device_info = car_device_info(entry, car.car_id, car.name)
        self._entry = entry
        self._car_id = car.car_id

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, signal_cars(self._entry.entry_id), self._handle_update)
        )
        self._read()

    @callback
    def _handle_update(self) -> None:
        self._read()
        self.async_write_ha_state()

    def _read(self) -> None:
        car = car_by_id(self._entry, self._car_id)
        if car is None:
            return
        state = get_car_sessions(self._entry.entry_id).state_of(self._entry, self._car_id)
        if state is None:
            # Not plugged in: the car's own figures as they are.
            state = car_state(car, CarSession(), read_car(self.hass, car), None)
        self._show(state)

    def _show(self, state: CarState) -> None:
        raise NotImplementedError


class PwMngtCarBatterySensor(PwMngtCarSensor):
    """The car's battery percent, with what was charged since its data."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"

    def __init__(self, entry: ConfigEntry, car: Car) -> None:
        super().__init__(entry, car, "car_battery", "Battery", "mdi:car-electric")

    def _show(self, state: CarState) -> None:
        self._attr_native_value = None if state.soc is None else round(state.soc)
        self._attr_extra_state_attributes = {"from_this_session": state.known}


class PwMngtCarRangeSensor(PwMngtCarSensor):
    _attr_native_unit_of_measurement = "km"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: ConfigEntry, car: Car) -> None:
        super().__init__(entry, car, "car_range", "Range", "mdi:map-marker-distance")

    def _show(self, state: CarState) -> None:
        self._attr_native_value = None if state.range_km is None else round(state.range_km)


class PwMngtCarDataUpdatedSensor(PwMngtCarSensor):
    """When the car's data is from -- Node-RED's "Update (minut)"."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: ConfigEntry, car: Car) -> None:
        super().__init__(entry, car, "car_data_updated", "Data updated", "mdi:clock-check-outline")

    def _show(self, state: CarState) -> None:
        self._attr_native_value = state.updated_at


def car_sensors(entry: ConfigEntry, car: Car) -> list[PwMngtCarSensor]:
    """Only for a car PwMngt can read."""
    if not car.intelligent:
        return []
    return [
        PwMngtCarBatterySensor(entry, car),
        PwMngtCarRangeSensor(entry, car),
        PwMngtCarDataUpdatedSensor(entry, car),
    ]
