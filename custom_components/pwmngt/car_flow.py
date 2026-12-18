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
    CAR_GUEST,
    CAR_KM_PER_KWH,
    CAR_NAME,
    CAR_PERIOD_WEEKDAYS,
    CAR_PERIODS,
    CAR_RANGE_ENTITY,
    CAR_REFRESH_ENTITY,
    CAR_SOC_ENTITY,
    CAR_STANDARD_CHARGERS,
)
from .devices import ev_installed, installed_chargers
from .properties.car_properties import (
    DEFAULT_CHARGE_LIMIT,
    DEFAULT_KM_PER_KWH,
    async_release_chargers,
    cars,
    standard_car,
)

_OPTIONAL_ENTITIES = (CAR_SOC_ENTITY, CAR_RANGE_ENTITY, CAR_DATA_UPDATED_ENTITY, CAR_REFRESH_ENTITY)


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


def car_schema(charger_options: list[selector.SelectOptionDict]) -> vol.Schema:
    """The dialog. The entity fields have no defaults: an emptied one must
    stay empty."""
    return vol.Schema(
        {
            vol.Required(CAR_NAME): selector.TextSelector(),
            vol.Required(CAR_BATTERY_KWH): _number(5, 250, 0.1, "kWh"),
            vol.Required(CAR_CHARGE_LIMIT, default=DEFAULT_CHARGE_LIMIT): _number(50, 100, 1, "%"),
            vol.Required(CAR_KM_PER_KWH, default=DEFAULT_KM_PER_KWH): _number(2, 12, 0.1, "km/kWh"),
            vol.Required(CAR_DAILY_LIMIT, default=CAR_DAILY_NONE): _choice(CAR_DAILY_LIMITS, "car_daily_limit"),
            vol.Required(CAR_CHARGE_PERIOD, default=CAR_PERIOD_WEEKDAYS): _choice(CAR_PERIODS, "car_charge_period"),
            vol.Optional(CAR_STANDARD_CHARGERS, default=[]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=charger_options, multiple=True, mode=selector.SelectSelectorMode.LIST
                )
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
        name = user_input[CAR_NAME].strip()
        taken = {car.name.casefold() for car in cars(self._entry_of_flow) if car.car_id != car_id}
        if not name or name.casefold() == CAR_GUEST:
            return {CAR_NAME: "car_name_invalid"}
        if name.casefold() in taken:
            return {CAR_NAME: "car_name_taken"}
        has_state = user_input.get(CAR_SOC_ENTITY) or user_input.get(CAR_RANGE_ENTITY)
        if user_input.get(CAR_REFRESH_ENTITY) and not has_state:
            return {CAR_REFRESH_ENTITY: "car_refresh_without_state"}
        return {}

    def _form(self, step_id: str, values: dict[str, Any], errors: dict[str, str]) -> SubentryFlowResult:
        options = [
            selector.SelectOptionDict(value=charger["id"], label=charger["name"])
            for charger in installed_chargers(self._entry_of_flow)
        ]
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(car_schema(options), values),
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
        data[CAR_STANDARD_CHARGERS] = sorted(data.get(CAR_STANDARD_CHARGERS) or [])
        async_release_chargers(self.hass, self._entry_of_flow, data[CAR_STANDARD_CHARGERS], car_id)
        return name, data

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
        return self._form("user", user_input or {CAR_STANDARD_CHARGERS: free}, errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        entry = self._entry_of_flow
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._errors(user_input, subentry.subentry_id)
            if not errors:
                title, data = self._take(user_input, subentry.subentry_id)
                return self.async_update_and_abort(entry, subentry, title=title, data_updates=data)
        return self._form(
            "reconfigure", user_input or {**subentry.data, CAR_NAME: subentry.title}, errors
        )
