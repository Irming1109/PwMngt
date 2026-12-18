import logging

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .data.charger_command import WHEN_NOW, WHEN_TONIGHT, signal_car_charge
from .devices import CHARGERS, installed_chargers
from .data.battery_charge_decision import (
    auto_detect_tomorrow_prices_entity_id,
    manual_night,
    signal_manual_charge_target,
)
from .properties import charger_properties, pv_properties
from .select import signal_start_manual_charge
from .data.savings_data import (
    ADJUSTABLE_SAVINGS_PERIODS,
    ADJUSTABLE_SAVINGS_TOTALS,
    signal_savings_adjust,
)

LOGGER = logging.getLogger(__name__)

SERVICE_ADJUST_SAVINGS = "adjust_savings"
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
ATTR_CHARGER = "charger"
ATTR_KM = "km"
ATTR_FULL = "full"
ATTR_WHEN = "when"
CAR_CHARGE_MIN_KM = 10
CAR_CHARGE_MAX_KM = 490
_CHARGER_IDS = [charger["id"] for charger in CHARGERS]

_CHARGE_CAR_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS),
        vol.Optional(ATTR_KM): vol.All(
            vol.Coerce(int), vol.Range(min=CAR_CHARGE_MIN_KM, max=CAR_CHARGE_MAX_KM)
        ),
        vol.Optional(ATTR_FULL, default=False): vol.Coerce(bool),
        vol.Optional(ATTR_WHEN, default=WHEN_NOW): vol.In([WHEN_NOW, WHEN_TONIGHT]),
    }
)

_RESET_CAR_CHARGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CHARGER): vol.In(_CHARGER_IDS),
        vol.Optional(ATTR_WHEN, default=WHEN_NOW): vol.In([WHEN_NOW, WHEN_TONIGHT]),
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

    def _send_car_charge(charger: str, when: str, km: int | None, full: bool, reset: bool) -> None:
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
        for entry in entries:
            async_dispatcher_send(
                hass, signal_car_charge(entry.entry_id), charger, when, km, full, reset
            )

    async def _charge_car(call: ServiceCall) -> None:
        """Issue #194: order a car charge -- km or full, now or tonight."""
        km = call.data.get(ATTR_KM)
        full = call.data[ATTR_FULL]
        if km is None and not full:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="car_charge_km_missing"
            )
        _send_car_charge(call.data[ATTR_CHARGER], call.data[ATTR_WHEN], None if full else km, full, False)

    async def _reset_car_charge(call: ServiceCall) -> None:
        """Issue #194: drop "Charge now" or "Charge tonight" -- a running
        charge for it stops."""
        _send_car_charge(call.data[ATTR_CHARGER], call.data[ATTR_WHEN], None, False, True)

    hass.services.async_register(
        DOMAIN, SERVICE_CHARGE_CAR, _charge_car, schema=_CHARGE_CAR_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RESET_CAR_CHARGE, _reset_car_charge, schema=_RESET_CAR_CHARGE_SCHEMA
    )
