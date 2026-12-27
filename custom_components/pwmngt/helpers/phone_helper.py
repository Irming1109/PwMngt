"""Issue #229: the phones PwMngt can send messages to -- the ones with the
Home Assistant app -- and the ones picked for it."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import slugify

from ..const import CONF_NOTIFY_TARGETS

_PREFIX = "mobile_app_"


def phones(hass: HomeAssistant) -> dict[str, str]:
    """mobile_app's notify action (without "notify.") -> the phone's name."""
    names = {
        slugify(f"{_PREFIX}{entry.data.get('device_name')}"): entry.title
        for entry in hass.config_entries.async_entries("mobile_app")
    }
    found = {
        action: names.get(action) or action.removeprefix(_PREFIX)
        for action in hass.services.async_services_for_domain("notify")
        if action.startswith(_PREFIX)
    }
    return dict(sorted(found.items(), key=lambda item: item[1].lower()))


def picked_phones(entry: ConfigEntry) -> list[str] | None:
    """The picked phones' actions. None: the user hasn't chosen yet -- the
    charger card then offers it; an empty list: no messages wanted."""
    picked = entry.options.get(CONF_NOTIFY_TARGETS)
    return list(picked) if isinstance(picked, list) else None
