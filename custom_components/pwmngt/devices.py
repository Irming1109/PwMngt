"""Device topology shared across PwMngt platforms.

This is the one place that defines which Home Assistant devices this
integration creates and how they relate to each other. Every platform file
(select.py, text.py, number.py, button.py, sensor.py) imports its
DeviceInfo builders from here rather than constructing DeviceInfo inline.

- hub_device_info(): the single "PwM" hub device (the integration itself).
- ev_device_info(): the single "PwM EV" device for the EV Charging
  segment (issue #192) -- the settings and the "Charger control" switch
  shared by all chargers -- nested under the hub.
- CHARGERS + charger_device_info(): one device per charger, nested under
  PwM EV (_via_ev()). CHARGERS is every charger PwMngt can have;
  installed_chargers() the ones set up in the wizard (issue #203), which
  the platforms and the data modules loop over. To scaffold another
  charger, add a dict to CHARGERS.
- car_device_info(): one device per car (issue #206), also under PwM EV.
- pv_device_info(): the single "PwM PV" Solar PV Plant device, also
  nested under the hub.

More related devices (e.g. a ground-source heat pump, pool control) will
likely be added the same way later: a new <name>_device_info() function
here (plus a list like CHARGERS if it's a multi-instance device type), then
wired into whichever platform files need it. Keep this file the single
source of truth for device topology rather than spreading DeviceInfo
construction across the platform files -- split it into multiple files
only if it grows large enough that a single file becomes hard to navigate.
"""

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import DeviceInfo

from .const import (
    CHARGER_OPTION_TYPE,
    CHARGER_TYPE_NOT_INSTALLED,
    CONF_CHARGERS,
    CONF_SEGMENTS,
    DOMAIN,
    SEGMENT_EV_CHARGING,
    SUBENTRY_TYPE_CAR,
)

# Issue #78: Home Assistant deprecated DeviceInfo's via_device (the hub's
# identifiers) for via_device_id (the hub's device registry id) -- it stops
# working in 2027.8, and already makes an entity_id rename of a nested
# device's entity fail (HA re-adds the entity and the deprecation report
# raises). Older versions (hacs.json allows 2025.3) don't know
# via_device_id and reject the whole DeviceInfo, so it is only used where
# Home Assistant lists via_device as deprecated.
_DEPRECATED_DEVICE_INFO = getattr(dr, "_DEPRECATED_DEVICE_INFO_PARAMETERS", None)
_VIA_DEVICE_ID_SUPPORTED = isinstance(_DEPRECATED_DEVICE_INFO, dict) and (
    "via_device" in _DEPRECATED_DEVICE_INFO
)
LOGGER = logging.getLogger(__name__)

_HUB_NAME = "PwM"
_MANUFACTURER = "Power Management"
# config entry id -> the hub device's registry id (async_register_hub_device()).
_HUB_DEVICE_IDS: dict[str, str] = {}
# config entry id -> the PwM EV device's registry id (same function).
_EV_DEVICE_IDS: dict[str, str] = {}
_EV_NAME = "PwM EV"
_EV_MODEL = "EV Charging"

CHARGERS = [
    {"id": "charger1", "name": "PwM Charger1"},
    {"id": "charger2", "name": "PwM Charger2"},
]


def ev_installed(entry: ConfigEntry) -> bool:
    """Issue #203: PwM EV exists only with the EV Charging segment on --
    and always until the chargers' picks are in the options, so their
    entities can be read for the migration
    (helpers/charger_options_helper.py)."""
    if not isinstance(entry.options.get(CONF_CHARGERS), dict):
        return True
    return SEGMENT_EV_CHARGING in entry.options.get(CONF_SEGMENTS, [])


def installed_chargers(entry: ConfigEntry) -> list[dict]:
    """Issue #203: the chargers set up in the wizard -- none without the EV
    Charging segment, and all of CHARGERS until the wizard's picks are in
    the options (helpers/charger_options_helper.py)."""
    stored = entry.options.get(CONF_CHARGERS)
    if not isinstance(stored, dict):
        return list(CHARGERS)
    if not ev_installed(entry):
        return []
    return [
        charger
        for charger in CHARGERS
        if stored.get(charger["id"], {}).get(CHARGER_OPTION_TYPE) not in (None, "", CHARGER_TYPE_NOT_INSTALLED)
    ]


def charger_device_info(entry: ConfigEntry, charger: dict) -> DeviceInfo:
    """Build the DeviceInfo for a charger device.

    The charger is linked to the PwM EV device (_via_ev()), so it shows up
    nested under "PwM EV" in the Home Assistant device list.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, charger["id"])},
        name=charger["name"],
        manufacturer=_MANUFACTURER,
        model="Charger",
        **_via_ev(entry),
    )


def car_device_info(entry: ConfigEntry, car_id: str, name: str) -> DeviceInfo:
    """Build the DeviceInfo for a car (issue #206), nested under PwM EV.
    Its entities are added with the car's config subentry, so deleting the
    car removes the device."""
    return DeviceInfo(
        identifiers={(DOMAIN, _car_identifier(car_id))},
        name=name,
        manufacturer=_MANUFACTURER,
        model="Car",
        **_via_ev(entry),
    )


def ev_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Build the DeviceInfo for the "PwM EV" device (issue #192).

    The EV Charging segment's own device, nested under the hub: the
    settings and the "Charger control" switch shared by every charger, so
    they live where one looks for them rather than on the hub or on one
    charger (an entity can belong to one device only).
    """
    return DeviceInfo(
        identifiers={(DOMAIN, _ev_identifier(entry))},
        name=_EV_NAME,
        manufacturer=_MANUFACTURER,
        model=_EV_MODEL,
        **_via_hub(entry),
    )


def hub_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Build the DeviceInfo for the main "PwM" hub device itself.

    Use this for entities that belong to the integration as a whole
    (general configuration) rather than to one specific charger.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=_HUB_NAME,
        manufacturer=_MANUFACTURER,
    )


def pv_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Build the DeviceInfo for the "PwM PV" Solar PV Plant device.

    A related device nested under the main hub (same _via_hub() as a
    charger), for configuration that belongs to the Solar PV Plant
    rather than to the hub in general or to a specific charger.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_pv")},
        name="PwM PV",
        manufacturer=_MANUFACTURER,
        model="Solar PV Plant",
        **_via_hub(entry),
    )


@callback
def async_register_hub_device(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Create (or find) the hub device -- and PwM EV under it -- before
    any platform adds entities, so the nested devices can name their
    parent by device id (issue #78). Called from async_setup_entry()
    before the platforms are forwarded."""
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=_HUB_NAME,
        manufacturer=_MANUFACTURER,
    )
    _HUB_DEVICE_IDS[entry.entry_id] = device.id
    _async_remove_uninstalled_devices(hass, entry)
    if not ev_installed(entry):
        _EV_DEVICE_IDS.pop(entry.entry_id, None)
        return
    ev_device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, _ev_identifier(entry))},
        name=_EV_NAME,
        manufacturer=_MANUFACTURER,
        model=_EV_MODEL,
        **_via_hub(entry),
    )
    _EV_DEVICE_IDS[entry.entry_id] = ev_device.id


@callback
def _async_remove_uninstalled_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Issue #203: a charger not set up in the wizard -- and PwM EV without
    the EV Charging segment -- is removed with all its entities (the device
    registry takes them along). Set up again, it is created again by the
    platforms, with default settings."""
    registry = dr.async_get(hass)
    identifiers = [
        charger["id"]
        for charger in CHARGERS
        if charger not in installed_chargers(entry)
    ]
    if not ev_installed(entry):
        identifiers.append(_ev_identifier(entry))
        identifiers += [
            _car_identifier(subentry.subentry_id)
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_CAR
        ]
    unwanted = {(DOMAIN, identifier) for identifier in identifiers}
    # Issue #208: looked up among this entry's own devices --
    # registry.async_get_device() is deprecated (identifiers are no longer
    # unique across config entries), and its successor isn't in HA 2025.3.
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if device.identifiers & unwanted:
            LOGGER.info("Removing device %s - not set up in the wizard", device.name)
            registry.async_remove_device(device.id)


_CAR_IDENTIFIER_PREFIX = "car_"


def _car_identifier(car_id: str) -> str:
    return f"{_CAR_IDENTIFIER_PREFIX}{car_id}"


def car_id_of_device(device: dr.DeviceEntry) -> str | None:
    """The car a device is (car_device_info()), None for any other device."""
    for identifier in device.identifiers:
        if identifier[0] == DOMAIN and identifier[1].startswith(_CAR_IDENTIFIER_PREFIX):
            return identifier[1].removeprefix(_CAR_IDENTIFIER_PREFIX)
    return None


def _ev_identifier(entry: ConfigEntry) -> str:
    return f"{entry.entry_id}_ev"


def _via_hub(entry: ConfigEntry) -> dict[str, Any]:
    """The DeviceInfo field that nests a device under the hub: via_device_id
    where Home Assistant supports it and the hub is registered, else the
    old via_device."""
    hub_device_id = _HUB_DEVICE_IDS.get(entry.entry_id)
    if _VIA_DEVICE_ID_SUPPORTED and hub_device_id:
        return {"via_device_id": hub_device_id}
    return {"via_device": (DOMAIN, entry.entry_id)}


def _via_ev(entry: ConfigEntry) -> dict[str, Any]:
    """The DeviceInfo field that nests a charger under PwM EV -- see
    _via_hub()."""
    ev_device_id = _EV_DEVICE_IDS.get(entry.entry_id)
    if _VIA_DEVICE_ID_SUPPORTED and ev_device_id:
        return {"via_device_id": ev_device_id}
    return {"via_device": (DOMAIN, _ev_identifier(entry))}
