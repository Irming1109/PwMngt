"""Issue #229: the phones PwMngt can send messages to -- the ones with the
Home Assistant app -- and the ones picked for it. Issue #231: what tells
them apart (model, user, when it last sent something new), and the sending."""

from __future__ import annotations

import functools
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from ..const import CONF_NOTIFY_TARGETS, DOMAIN

LOGGER = logging.getLogger(__name__)

_PREFIX = "mobile_app_"
# Recorder's default purge_keep_days: there is nothing older to look at.
_SEEN_DAYS = 10
_SEEN_DOMAINS = ("sensor", "binary_sensor", "device_tracker")
_NO_VALUE = ("unknown", "unavailable")


def _phone_entries(hass: HomeAssistant) -> dict[str, ConfigEntry]:
    """mobile_app's notify action (without "notify.") -> the phone's entry."""
    return {
        slugify(f"{_PREFIX}{entry.data.get('device_name')}"): entry
        for entry in hass.config_entries.async_entries("mobile_app")
    }


def _phone_name(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """The name given in Home Assistant, otherwise the one in the app. The
    entry's title is the name from when the phone was added: two phones of
    the same model could both be "SM-S921B" (issue #231)."""
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    by_user = next((device.name_by_user for device in devices if device.name_by_user), None)
    return by_user or entry.data.get("device_name") or entry.title


def phones(hass: HomeAssistant) -> dict[str, str]:
    """mobile_app's notify action (without "notify.") -> the phone's name."""
    entries = _phone_entries(hass)
    found = {
        action: _phone_name(hass, entries[action]) if action in entries else action.removeprefix(_PREFIX)
        for action in hass.services.async_services_for_domain("notify")
        if action.startswith(_PREFIX)
    }
    return dict(sorted(found.items(), key=lambda item: item[1].lower()))


def _model(entry: ConfigEntry) -> str:
    maker = str(entry.data.get("manufacturer") or "")
    model = str(entry.data.get("model") or "")
    return f"{maker[:1].upper()}{maker[1:]} {model}".strip()


def last_new_value(states: Iterable[State], start: datetime) -> datetime | None:
    """When the entity last got another value. A restart of Home Assistant
    writes the old value again, so only a change counts -- and not the value
    it already had at the start."""
    last = None
    value = None
    for state in states:
        if state.state in _NO_VALUE:
            continue
        if state.state != value and state.last_changed > start:
            last = state.last_changed
        value = state.state
    return last


async def _async_last_seen(hass: HomeAssistant, entries: Iterable[ConfigEntry]) -> dict[str, datetime] | None:
    """entry_id -> when the phone last sent something new. None: Recorder
    can't tell."""
    if "recorder" not in hass.config.components:
        return None
    registry = er.async_get(hass)
    owner = {
        entity.entity_id: entry.entry_id
        for entry in entries
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.domain in _SEEN_DOMAINS and not entity.disabled_by
    }
    if not owner:
        return {}
    start = dt_util.utcnow() - timedelta(days=_SEEN_DAYS)
    try:
        from homeassistant.components.recorder import get_instance, history

        history_of = await get_instance(hass).async_add_executor_job(
            functools.partial(
                history.get_significant_states,
                hass,
                start,
                None,
                list(owner),
                significant_changes_only=False,
                no_attributes=True,
            )
        )
    except Exception:  # noqa: BLE001 -- the list is still usable without it
        LOGGER.warning("Could not read when the phones were last seen", exc_info=True)
        return None
    seen: dict[str, datetime] = {}
    for entity_id, states in history_of.items():
        last = last_new_value(states, start)
        entry_id = owner[entity_id]
        if last and (entry_id not in seen or last > seen[entry_id]):
            seen[entry_id] = last
    return seen


async def async_phone_list(hass: HomeAssistant, user_id: str | None = None) -> list[dict]:
    """Issue #231: the phones with what tells them apart -- in use first,
    the given user's own before the others', then the latest seen. "old":
    nothing new for _SEEN_DAYS days."""
    entries = _phone_entries(hass)
    seen = await _async_last_seen(hass, entries.values())
    found = []
    for action, name in phones(hass).items():
        entry = entries.get(action)
        owner_id = entry.data.get("user_id") if entry else None
        owner = await hass.auth.async_get_user(owner_id) if owner_id else None
        last = seen.get(entry.entry_id) if seen and entry else None
        found.append(
            {
                "action": action,
                "name": name,
                "model": _model(entry) if entry else "",
                "user": owner.name if owner else None,
                "own": bool(user_id) and owner_id == user_id,
                "last_seen": last.isoformat() if last else None,
                "old": seen is not None and entry is not None and last is None,
            }
        )
    # Sorted twice: phones() has already put equal ones in name order.
    found.sort(key=lambda phone: phone["last_seen"] or "", reverse=True)
    found.sort(key=lambda phone: (phone["old"], not phone["own"]))
    return found


def picked_phones(entry: ConfigEntry) -> list[str] | None:
    """The picked phones' actions. None: the user hasn't chosen yet -- the
    charger card then offers it; an empty list: no messages wanted."""
    picked = entry.options.get(CONF_NOTIFY_TARGETS)
    return list(picked) if isinstance(picked, list) else None


async def async_message_text(hass: HomeAssistant, key: str, placeholders: dict[str, str]) -> tuple[str, str]:
    """(title, message) of the text `key` under "issues", in Home
    Assistant's language."""
    texts = await async_get_translations(hass, hass.config.language, "issues", [DOMAIN])
    prefix = f"component.{DOMAIN}.issues.{key}"
    title = texts.get(f"{prefix}.title", "PwMngt")
    message = texts.get(f"{prefix}.description", key)
    for name, value in placeholders.items():
        title = title.replace(f"{{{name}}}", value)
        message = message.replace(f"{{{name}}}", value)
    return title, message


async def async_send_message(hass: HomeAssistant, phone: str, title: str, message: str, tag: str) -> None:
    await hass.services.async_call(
        "notify",
        phone,
        {
            "title": title,
            "message": message,
            # ttl and priority: Android delivers it at once on a sleeping
            # phone. The tag replaces an older message.
            "data": {"tag": f"{DOMAIN}_{tag}", "ttl": 0, "priority": "high"},
        },
        blocking=True,
    )
