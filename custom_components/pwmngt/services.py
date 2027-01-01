import logging

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import CAR_READY_BY_HOURS, CAR_TONIGHT_ORDER, CONF_NOTIFY_TARGETS, DOMAIN
from .data.car_data import async_state_car, get_car_sessions
from .data import car_battery
from .data.charger_command import (
    WAY_CHEAPEST,
    WAY_MIDNIGHT,
    WHEN_NOW,
    WHEN_TONIGHT,
    battery_blocked,
    signal_car_charge,
    signal_change_car_battery,
    signal_charger_setting,
)
from .devices import CHARGERS, installed_chargers
from .data.battery_charge_decision import (
    auto_detect_tomorrow_prices_entity_id,
    manual_night,
    signal_manual_charge_target,
)
from .helpers.state_helper import read_float_state
from .helpers.phone_helper import async_message_text, async_phone_list, async_send_message, phones
from .properties import charger_properties, pv_properties
from .properties.car_properties import DEFAULT_READY_BY, async_update_car
from .select import signal_start_manual_charge
from .data.price_difference_advice import signal_ignore_price_advice
from .data.savings_data import (
    ADJUSTABLE_SAVINGS_PERIODS,
    ADJUSTABLE_SAVINGS_TOTALS,
    signal_savings_adjust,
)

LOGGER = logging.getLogger(__name__)

SERVICE_ADJUST_SAVINGS = "adjust_savings"
SERVICE_IGNORE_PRICE_ADVICE = "ignore_price_difference_advice"
ATTR_TOTAL = "total"
ATTR_AMOUNT = "amount"

_ADJUST_SAVINGS_SCHEMA = vol.Schema(
    {
        # Issue #53: the period totals too (today / this month / this year).
        vol.Required(ATTR_TOTAL): vol.In(
            list(ADJUSTABLE_SAVINGS_TOTALS) + list(ADJUSTABLE_SAVINGS_PERIODS)
        ),
        vol.Required(ATTR_AMOUNT): vol.Coerce(float),
    }
)

# Issue #105: the night's charge target -- 0 (or anything at/below the min
# SoC) means no grid charge tonight.
SERVICE_SET_NIGHT_CHARGE_TARGET = "set_night_charge_target"
SERVICE_RESET_NIGHT_CHARGE_TARGET = "reset_night_charge_target"
ATTR_TARGET = "target"

# Issue #112: a manual "Charge now" at a share of Battery max charge effect
# (25/50/75/100 %) that stops at a chosen SoC.
SERVICE_CHARGE_NOW = "charge_now"
ATTR_POWER = "power"
ATTR_TARGET_SOC = "target_soc"

_CHARGE_NOW_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_POWER): vol.All(vol.Coerce(int), vol.In([25, 50, 75, 100])),
        vol.Optional(ATTR_TARGET_SOC, default=100): vol.All(vol.Coerce(float), vol.Range(min=1, max=100)),
    }
)

# Issue #194: "Charge now" / "Charge tonight" for a car -- km (10-490 in
# steps of 10) or full (until the car stops), and their reset. The charger
# card's slider (#201) goes on to 500, which it sends as full.
SERVICE_CHARGE_CAR = "charge_car"
SERVICE_RESET_CAR_CHARGE = "reset_car_charge"
ATTR_CAR = "car"
ATTR_CHARGER = "charger"
ATTR_KM = "km"
ATTR_FULL = "full"
ATTR_WHEN = "when"
CAR_CHARGE_MIN_KM = 10
CAR_CHARGE_MAX_KM = 490
_CHARGER_IDS = [charger["id"] for charger in CHARGERS]

# Issue #198: "Full" tonight -- in the cheapest hours, done by an hour, or
# from midnight -- and what is on a car PwMngt can't read.
SERVICE_SET_CAR_STATE = "set_car_state"
# Issue #229: the phones told when a car doesn't charge; none = no messages.
SERVICE_SET_MESSAGE_PHONES = "set_message_phones"
ATTR_PHONES = "phones"
_SET_MESSAGE_PHONES_SCHEMA = vol.Schema({vol.Required(ATTR_PHONES): vol.All(cv.ensure_list, [cv.string])})
# Issue #231: what tells the phones apart, and a test message to one.
SERVICE_GET_MESSAGE_PHONES = "get_message_phones"
SERVICE_TEST_MESSAGE_PHONE = "test_message_phone"
ATTR_PHONE = "phone"
_TEST_MESSAGE_PHONE_SCHEMA = vol.Schema({vol.Required(ATTR_PHONE): cv.string})
ATTR_WAY = "way"
ATTR_READY_BY = "ready_by"
ATTR_CAR_PERCENT = "car_percent"
ATTR_CAR_KM = "car_km"
# Issue #200: "Charge now" with the house battery -- the way and the SoC it
# stops discharging at; set_car_battery changes them while it runs.
SERVICE_SET_CAR_BATTERY = "set_car_battery"
ATTR_BATTERY_WAY = "battery_way"
ATTR_BATTERY_STOP_SOC = "battery_stop_soc"
_STOP_SOC = vol.All(vol.Coerce(int), vol.Range(min=5, max=95))
_CAR_STATE_FIELDS = {
    vol.Exclusive(ATTR_CAR_PERCENT, "car_state"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
    vol.Exclusive(ATTR_CAR_KM, "car_state"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1500)),
}

_CHARGE_CAR_SCHEMA = vol.Schema(
    {
        **_CAR_STATE_FIELDS,
        vol.Optional(ATTR_WAY): vol.In([WAY_CHEAPEST, WAY_MIDNIGHT]),
        vol.Optional(ATTR_READY_BY, default=DEFAULT_READY_BY): vol.All(
            vol.Coerce(int), vol.In(CAR_READY_BY_HOURS)
        ),
        vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS),
        vol.Optional(ATTR_KM): vol.All(
            vol.Coerce(int), vol.Range(min=CAR_CHARGE_MIN_KM, max=CAR_CHARGE_MAX_KM)
        ),
        vol.Optional(ATTR_FULL, default=False): vol.Coerce(bool),
        vol.Optional(ATTR_WHEN, default=WHEN_NOW): vol.In([WHEN_NOW, WHEN_TONIGHT]),
        vol.Inclusive(ATTR_BATTERY_WAY, "battery"): vol.In(car_battery.WAYS),
        vol.Inclusive(ATTR_BATTERY_STOP_SOC, "battery"): _STOP_SOC,
    }
)

_SET_CAR_BATTERY_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS),
        vol.Required(ATTR_BATTERY_WAY): vol.In([*car_battery.WAYS, car_battery.WAY_OFF]),
        vol.Optional(ATTR_BATTERY_STOP_SOC): _STOP_SOC,
    }
)

_SET_CAR_STATE_SCHEMA = vol.All(
    vol.Schema({vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS), **_CAR_STATE_FIELDS}),
    cv.has_at_least_one_key(ATTR_CAR_PERCENT, ATTR_CAR_KM),
)

_RESET_CAR_CHARGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS),
        vol.Optional(ATTR_WHEN, default=WHEN_NOW): vol.In([WHEN_NOW, WHEN_TONIGHT]),
        # Issue #217: "Charge tonight" that waits on a car that is away.
        vol.Optional(ATTR_CAR): vol.All(vol.Coerce(str), vol.Length(min=1)),
    }
)

_SET_NIGHT_CHARGE_TARGET_SCHEMA = vol.Schema(
    {vol.Required(ATTR_TARGET): vol.All(vol.Coerce(float), vol.Range(min=0, max=100))}
)


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register the pwmngt integration's services (actions). Called from
    async_setup_entry, so registering is skipped when already done."""
    if hass.services.has_service(DOMAIN, SERVICE_CHARGE_NOW):
        return

    async def _adjust_savings(call: ServiceCall) -> None:
        """Issue #46: correct one of the savings running totals by an
        amount (DKK) -- e.g. what a wrongly mapped counter booked. Issue
        #53: or one of the period totals, e.g. to start "this year" from
        an existing utility meter."""
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            async_dispatcher_send(
                hass,
                signal_savings_adjust(entry.entry_id),
                call.data[ATTR_TOTAL],
                call.data[ATTR_AMOUNT],
            )

    hass.services.async_register(
        DOMAIN, SERVICE_ADJUST_SAVINGS, _adjust_savings, schema=_ADJUST_SAVINGS_SCHEMA
    )

    def _send_manual_target(target: float | None) -> None:
        """Issue #105: to each entry's Battery charge status -- refused up
        front when there is no night plan to change (manual_night())."""
        now = dt_util.now()
        tomorrow_id = auto_detect_tomorrow_prices_entity_id(hass)
        tomorrow_state = hass.states.get(tomorrow_id) if tomorrow_id else None
        tomorrow_out = tomorrow_state is not None and tomorrow_state.state == "on"
        sent = False
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            status_id = pv_properties.battery_charge_status_entity_id(hass, entry)
            status = hass.states.get(status_id) if status_id else None
            if status is None or manual_night(
                status.state, dict(status.attributes), now, tomorrow_out
            ) is None:
                continue
            async_dispatcher_send(hass, signal_manual_charge_target(entry.entry_id), target)
            sent = True
        if not sent:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_night_plan"
            )

    async def _set_night_charge_target(call: ServiceCall) -> None:
        """Issue #105: the user's own charge target (%) for one night."""
        _send_manual_target(call.data[ATTR_TARGET])

    async def _reset_night_charge_target(call: ServiceCall) -> None:
        """Issue #105: back to the automation's own night plan."""
        _send_manual_target(None)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_NIGHT_CHARGE_TARGET,
        _set_night_charge_target,
        schema=_SET_NIGHT_CHARGE_TARGET_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESET_NIGHT_CHARGE_TARGET, _reset_night_charge_target
    )

    async def _ignore_price_advice(_call: ServiceCall) -> None:
        """Issue #242: hide the battery card's message until the price
        difference is changed."""
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            async_dispatcher_send(hass, signal_ignore_price_advice(entry.entry_id))

    hass.services.async_register(
        DOMAIN, SERVICE_IGNORE_PRICE_ADVICE, _ignore_price_advice, schema=vol.Schema({})
    )

    async def _charge_now(call: ServiceCall) -> None:
        """Issue #112: start a manual charge that stops at target_soc."""
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            async_dispatcher_send(
                hass,
                signal_start_manual_charge(entry.entry_id),
                f"charge_now_{call.data[ATTR_POWER]}",
                call.data[ATTR_TARGET_SOC],
            )

    hass.services.async_register(
        DOMAIN, SERVICE_CHARGE_NOW, _charge_now, schema=_CHARGE_NOW_SCHEMA
    )

    def _check_charger(charger: str, reset: bool = False) -> list:
        """The entries to act on -- refused for a charger PwMngt can't run."""
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        # Issue #203: only a charger set up in the wizard exists.
        if not any(charger in (c["id"] for c in installed_chargers(entry)) for entry in entries):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="charger_not_installed",
                translation_placeholders={"charger": charger},
            )
        # Issue #202: its operator (Enkel Energi) runs it -- nothing to order.
        if not reset and any(
            charger_properties.operator_controlled(hass, entry, charger) for entry in entries
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="charger_operator_control",
                translation_placeholders={"charger": charger},
            )
        return entries

    def _state_car(entry, charger: str, data: dict) -> bool:
        """Issue #198: take what the user stated is on the car, if anything."""
        percent, km = data.get(ATTR_CAR_PERCENT), data.get(ATTR_CAR_KM)
        if percent is None and km is None:
            return False
        async_state_car(hass, entry, charger, percent, km)
        return True

    def _night_way(entry, charger: str, data: dict) -> tuple[str, int]:
        """Issue #198: how "Charge tonight" is charged, and the hour it is
        done by. Km always get the cheapest hours. For "Full", left out:
        the cheapest hours for a car PwMngt reads itself, or whose battery is
        given with the order. Refused when a chosen "cheapest" can't be
        planned."""
        sessions = get_car_sessions(entry.entry_id)
        car = sessions.current_car(entry, charger)
        if not data[ATTR_FULL]:
            return WAY_CHEAPEST, data[ATTR_READY_BY]
        given = ATTR_CAR_PERCENT in data or ATTR_CAR_KM in data
        way = data.get(ATTR_WAY)
        if way is None:
            way = WAY_CHEAPEST if car is not None and (car.intelligent or given) else WAY_MIDNIGHT
        if way == WAY_MIDNIGHT:
            return way, DEFAULT_READY_BY
        if car is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_guest_midnight_only")
        if not car.intelligent and not given and sessions.session(charger).stated_at is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_state_missing")
        return way, data[ATTR_READY_BY]

    def _check_battery(entry, stop_soc: int | None) -> None:
        """Issue #200: refused while the battery can't charge a car, or has
        nothing above the stop SoC."""
        if not charger_properties.charger_control_on(hass, entry):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_battery_no_control")
        if battery_blocked(hass, entry) is not None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_battery_not_now")
        entity_id = pv_properties.battery_soc_entity_id(hass, entry)
        soc = read_float_state(hass.states.get(entity_id)) if entity_id else None
        lowest = pv_properties.battery_min_soc(hass, entry)
        if stop_soc is None or soc is None or not lowest <= stop_soc < soc:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="car_battery_stop_soc",
                translation_placeholders={"lowest": f"{lowest:g}", "soc": f"{soc or 0:g}"},
            )

    async def _set_car_battery(call: ServiceCall) -> None:
        """Issue #200: change or stop the house battery's part of a running
        (or waiting) "Charge now" -- the km go on counting."""
        charger, way = call.data[ATTR_CHARGER], call.data[ATTR_BATTERY_WAY]
        stop_soc = call.data.get(ATTR_BATTERY_STOP_SOC)
        for entry in _check_charger(charger):
            command_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_{charger}_charger_command"
            )
            command = hass.states.get(command_id) if command_id else None
            if command is None or not (
                command.attributes.get("charge_now_full") or command.attributes.get("charge_now_km")
            ):
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_battery_no_charge")
            off = way == car_battery.WAY_OFF
            if not off:
                _check_battery(entry, stop_soc)
            async_dispatcher_send(
                hass, signal_change_car_battery(entry.entry_id), charger, None if off else way, None if off else stop_soc
            )

    async def _charge_car(call: ServiceCall) -> None:
        """Issue #194: order a car charge -- km or full, now or tonight."""
        km = call.data.get(ATTR_KM)
        full = call.data[ATTR_FULL]
        if km is None and not full:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="car_charge_km_missing"
            )
        charger, when = call.data[ATTR_CHARGER], call.data[ATTR_WHEN]
        battery_way, stop_soc = call.data.get(ATTR_BATTERY_WAY), call.data.get(ATTR_BATTERY_STOP_SOC)
        if battery_way is not None and when != WHEN_NOW:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_battery_now_only")
        for entry in _check_charger(charger):
            if battery_way is not None:
                _check_battery(entry, stop_soc)
            way, ready_by = WAY_MIDNIGHT, DEFAULT_READY_BY
            if when == WHEN_TONIGHT:
                way, ready_by = _night_way(entry, charger, call.data)
            _state_car(entry, charger, call.data)
            async_dispatcher_send(
                hass,
                signal_car_charge(entry.entry_id),
                charger, when, None if full else km, full, False, way, ready_by, battery_way, stop_soc,
            )

    async def _set_car_state(call: ServiceCall) -> None:
        """Issue #198: what is on the car now, for a car PwMngt can't read --
        the daily charge to "Full" can then use the cheapest hours."""
        charger = call.data[ATTR_CHARGER]
        for entry in _check_charger(charger):
            car = get_car_sessions(entry.entry_id).current_car(entry, charger)
            if car is None or car.intelligent:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="car_state_not_used")
            _state_car(entry, charger, call.data)
            async_dispatcher_send(hass, signal_charger_setting(entry.entry_id))

    async def _reset_car_charge(call: ServiceCall) -> None:
        """Issue #194: drop "Charge now" or "Charge tonight" -- a running
        charge for it stops."""
        charger = call.data[ATTR_CHARGER]
        for entry in _check_charger(charger, reset=True):
            if car_id := call.data.get(ATTR_CAR):
                async_update_car(hass, entry, car_id, {CAR_TONIGHT_ORDER: None})
                async_dispatcher_send(hass, signal_charger_setting(entry.entry_id))
                continue
            async_dispatcher_send(
                hass, signal_car_charge(entry.entry_id), charger, call.data[ATTR_WHEN], None, False, True
            )

    def _known_phones(actions: list[str]) -> list[str]:
        known = phones(hass)
        picked = [phone.removeprefix("notify.") for phone in actions]
        for phone in picked:
            if phone not in known:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="phone_unknown",
                    translation_placeholders={"phone": phone},
                )
        return picked

    async def _get_message_phones(call: ServiceCall) -> ServiceResponse:
        """Issue #231: for the charger card, when its list is opened."""
        return {"phones": await async_phone_list(hass, call.context.user_id)}

    async def _test_message_phone(call: ServiceCall) -> None:
        """Issue #231: shows which phone it is, and that messages work."""
        (phone,) = _known_phones([call.data[ATTR_PHONE]])
        title, message = await async_message_text(hass, "phone_test", {"phone": phones(hass)[phone]})
        await async_send_message(hass, phone, title, message, "phone_test")

    async def _set_message_phones(call: ServiceCall) -> None:
        """Issue #229: also from the charger card."""
        picked = _known_phones(call.data[ATTR_PHONES])
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_NOTIFY_TARGETS: picked})
            async_dispatcher_send(hass, signal_charger_setting(entry.entry_id))

    hass.services.async_register(
        DOMAIN, SERVICE_SET_MESSAGE_PHONES, _set_message_phones, schema=_SET_MESSAGE_PHONES_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_MESSAGE_PHONES,
        _get_message_phones,
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_TEST_MESSAGE_PHONE, _test_message_phone, schema=_TEST_MESSAGE_PHONE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CHARGE_CAR, _charge_car, schema=_CHARGE_CAR_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_CAR_BATTERY, _set_car_battery, schema=_SET_CAR_BATTERY_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_CAR_STATE, _set_car_state, schema=_SET_CAR_STATE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESET_CAR_CHARGE, _reset_car_charge, schema=_RESET_CAR_CHARGE_SCHEMA
    )
