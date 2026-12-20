"""The "Add car" dialog on PwMngt's page under Devices & services (issue
#206) -- also where a car is changed; Home Assistant deletes it there. See
properties/car_properties.py for what the fields become."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigSubentryFlow, SubentryFlowResult
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CAR_BATTERY_KWH,
    CAR_CHARGE_LIMIT,
    CAR_CHARGE_PERIOD,
    CAR_DAILY_LIMIT,
    CAR_DAILY_LIMITS,
    CAR_DAILY_NONE,
    CAR_DATA_UPDATED_ENTITY,
    CAR_EFFICIENCY_ENTITY,
    CAR_KM_PER_KWH,
    CAR_NAME,
    CAR_PERIOD_WEEKDAYS,
    CAR_PERIODS,
    CAR_PHASES,
    CAR_PHASES_AUTO,
    CAR_PHASES_OPTIONS,
    CAR_RANGE_ENTITY,
    CAR_REFRESH_ENTITY,
    CAR_SOC_ENTITY,
    CAR_STANDARD_CHARGERS,
)
from .devices import ev_installed, installed_chargers
from .properties.car_properties import (
    DEFAULT_CHARGE_LIMIT,
    DEFAULT_KM_PER_KWH,
    EFFICIENCY_UNITS,
    async_apply_standard,
    cars,
    reassign_standard,
    standard_cars,
    car_name_error,
    km_per_kwh_from,
    standard_car,
)
from .helpers.state_helper import read_float_state

_OPTIONAL_ENTITIES = (
    CAR_SOC_ENTITY,
    CAR_RANGE_ENTITY,
    CAR_DATA_UPDATED_ENTITY,
    CAR_REFRESH_ENTITY,
    CAR_EFFICIENCY_ENTITY,
)


def _number(minimum: float, maximum: float, step: float, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _choice(options: list[str], translation_key: str) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            translation_key=translation_key,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _entity(*domains: str) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=list(domains)))


def car_schema(charger_options: list[selector.SelectOptionDict], km_from_car: bool = False) -> vol.Schema:
    """The dialog. The entity fields have no defaults: an emptied one must
    stay empty. Issue #211: the efficiency sensor comes right above km/kWh,
    which isn't shown while a sensor gives it (km_from_car) -- it can't be
    set by hand then."""
    fields: dict = {
        vol.Required(CAR_NAME): selector.TextSelector(),
        vol.Required(CAR_BATTERY_KWH): _number(5, 250, 0.1, "kWh"),
        vol.Required(CAR_CHARGE_LIMIT, default=DEFAULT_CHARGE_LIMIT): _number(50, 100, 1, "%"),
        vol.Optional(CAR_EFFICIENCY_ENTITY): _entity("sensor"),
    }
    if not km_from_car:
        fields[vol.Required(CAR_KM_PER_KWH, default=DEFAULT_KM_PER_KWH)] = _number(2, 12, 0.1, "km/kWh")
    return vol.Schema(
        {
            **fields,
            vol.Required(CAR_DAILY_LIMIT, default=CAR_DAILY_NONE): _choice(CAR_DAILY_LIMITS, "car_daily_limit"),
            vol.Required(CAR_CHARGE_PERIOD, default=CAR_PERIOD_WEEKDAYS): _choice(CAR_PERIODS, "car_charge_period"),
            # What PwMngt has found; a wrong one can be put right here.
            vol.Required(CAR_PHASES, default=CAR_PHASES_AUTO): _choice(CAR_PHASES_OPTIONS, "car_phases"),
            # One charger at most (Claus 2026-12-20) -- stored as a list.
            vol.Optional(CAR_STANDARD_CHARGERS): selector.SelectSelector(
                selector.SelectSelectorConfig(options=charger_options, mode=selector.SelectSelectorMode.DROPDOWN)
            ),
            vol.Optional(CAR_SOC_ENTITY): _entity("sensor"),
            vol.Optional(CAR_RANGE_ENTITY): _entity("sensor"),
            vol.Optional(CAR_DATA_UPDATED_ENTITY): _entity("sensor"),
            vol.Optional(CAR_REFRESH_ENTITY): _entity("button", "input_button", "script"),
        }
    )


class PwMngtCarSubentryFlow(ConfigSubentryFlow):
    """Add or change a car."""

    @property
    def _entry_of_flow(self):
        # _get_entry() only exists in newer Home Assistant versions.
        return self.hass.config_entries.async_get_known_entry(self.handler[0])

    def _errors(self, user_input: dict[str, Any], car_id: str | None) -> dict[str, str]:
        if error := car_name_error(self._entry_of_flow, user_input[CAR_NAME].strip(), car_id):
            return {CAR_NAME: error}
        has_state = user_input.get(CAR_SOC_ENTITY) or user_input.get(CAR_RANGE_ENTITY)
        if user_input.get(CAR_REFRESH_ENTITY) and not has_state:
            return {CAR_REFRESH_ENTITY: "car_refresh_without_state"}
        efficiency = user_input.get(CAR_EFFICIENCY_ENTITY)
        if efficiency:
            state = self.hass.states.get(efficiency)
            unit = state.attributes.get("unit_of_measurement") if state else None
            if unit not in EFFICIENCY_UNITS:
                return {CAR_EFFICIENCY_ENTITY: "car_efficiency_unit"}
        return {}

    def _form(
        self, step_id: str, values: dict[str, Any], errors: dict[str, str], km_from_car: bool = False
    ) -> SubentryFlowResult:
        options = [
            selector.SelectOptionDict(value=charger["id"], label=charger["name"])
            for charger in installed_chargers(self._entry_of_flow)
        ]
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(car_schema(options, km_from_car), values),
            errors=errors,
        )

    @callback
    def _take(self, user_input: dict[str, Any], car_id: str | None) -> tuple[str, dict[str, Any]]:
        """The car's name and data; its chargers leave their former
        standard car."""
        data = dict(user_input)
        name = data.pop(CAR_NAME).strip()
        for key in _OPTIONAL_ENTITIES:
            data[key] = data.get(key) or None
        if CAR_PHASES in data:
            data[CAR_PHASES] = None if data[CAR_PHASES] == CAR_PHASES_AUTO else int(data[CAR_PHASES])
        chosen = data.get(CAR_STANDARD_CHARGERS) or None
        if isinstance(chosen, list):
            chosen = chosen[0] if chosen else None
        data[CAR_STANDARD_CHARGERS] = [chosen] if chosen else []
        # Issue #211: the sensor's value at once, when it has one -- else
        # the typed km/kWh (or the last one) until it reports.
        if data[CAR_EFFICIENCY_ENTITY]:
            state = self.hass.states.get(data[CAR_EFFICIENCY_ENTITY])
            km_per_kwh = km_per_kwh_from(
                read_float_state(state), state.attributes.get("unit_of_measurement") if state else None
            )
            if km_per_kwh is not None:
                data[CAR_KM_PER_KWH] = km_per_kwh
        self._move_standard(chosen, car_id)
        return name, data

    @callback
    def _move_standard(self, chosen: str | None, car_id: str | None) -> None:
        """The other cars follow: a charger has one standard car and a car
        one charger (reassign_standard())."""
        entry = self._entry_of_flow
        current = standard_cars(entry)
        if car_id is not None and chosen is not None:
            car_ids = [car.car_id for car in cars(entry)]
            mapping = reassign_standard(current, chosen, car_id, car_ids)
        else:
            # A new car takes the charger from its former standard car; a car
            # that leaves its charger leaves it without one.
            mapping = {cid: car for cid, car in current.items() if cid != chosen and car != car_id}
        async_apply_standard(self.hass, entry, mapping, skip_car_id=car_id)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        entry = self._entry_of_flow
        if not ev_installed(entry) or not installed_chargers(entry):
            return self.async_abort(reason="no_chargers")
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._errors(user_input, None)
            if not errors:
                title, data = self._take(user_input, None)
                return self.async_create_entry(title=title, data=data)
        # Suggested: every charger that has no standard car yet.
        free = [c["id"] for c in installed_chargers(entry) if standard_car(entry, c["id"]) is None]
        suggested = {CAR_STANDARD_CHARGERS: free[0]} if free else {}
        return self._form("user", user_input or suggested, errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        entry = self._entry_of_flow
        subentry = self._get_reconfigure_subentry()
        km_from_car = bool(subentry.data.get(CAR_EFFICIENCY_ENTITY))
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._errors(user_input, subentry.subentry_id)
            if not errors:
                title, data = self._take(user_input, subentry.subentry_id)
                return self.async_update_and_abort(entry, subentry, title=title, data_updates=data)
        saved = {
            **subentry.data,
            CAR_NAME: subentry.title,
            CAR_PHASES: str(subentry.data.get(CAR_PHASES) or CAR_PHASES_AUTO),
        }
        standard = subentry.data.get(CAR_STANDARD_CHARGERS) or []
        saved.pop(CAR_STANDARD_CHARGERS, None)
        if standard:
            saved[CAR_STANDARD_CHARGERS] = standard[0]
        return self._form("reconfigure", user_input or saved, errors, km_from_car)
