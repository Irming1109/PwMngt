![Current Release](https://img.shields.io/github/release/Irming1109/PwMngt/all.svg?style=plastic)
![Github All Releases](https://img.shields.io/github/downloads/Irming1109/PwMngt/total.svg?style=plastic)
<!--![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=plastic)-->

# Power Management (PwMngt)

A Home Assistant custom integration for monitoring and managing home power: a Solar PV Plant (production, battery, consumption and spot price) and EV charging, with a pool segment and PV-surplus automation planned. It's a native re-implementation of automations originally built in Node-RED.

Not suitable for general usage yet -- the Solar PV Plant and EV Charging sides are live, but still under active development (see [Status](#status)).

## Table of Content

[**Installation**](#installation)

[**Setup**](#setup)

[**Status**](#status)

## Installation

### Add custom repository to HACS:

*   See [this link](https://www.hacs.xyz/docs/faq/custom_repositories/) for how to add a custom repository to HACS.
*   Add `https://github.com/Irming1109/PwMngt` as a custom repository of type Integration.
*   Search for and install the "Power Management" integration.
*   Restart Home Assistant.

### Manual installation:

*   Download the latest release.
*   Unpack the release and copy the `custom_components/pwmngt` directory into the `custom_components` directory of your Home Assistant installation.
*   Restart Home Assistant.

## Setup

Go to Home Assistant > Settings > Devices & services > Add integration, and add "Power Management" _(if it doesn't show, try CTRL+F5 to force a refresh of the page)_.

The setup wizard first asks you to map PwMngt's Solar PV Plant fields (battery, PV production, grid, spot price, etc.) to your own existing entities -- this segment is mandatory. You can then opt in to the EV Charging segment. The Pool and PV Surplus segments can be picked too, but have nothing to set up yet (see Status below).

The same wizard is reachable afterwards from the integration's "Configure" option, to change entity mappings or segments later.

## Status

Live and working:

*   **Solar PV Plant:** PV production, battery, grid, house consumption and prices, the solar forecast, and savings, export and grid purchase cost per day, month and year.
*   **Battery control:** plans the night's grid charge from prices, solar forecast and consumption, protects the battery for the expensive hours, sells from it when the price is right, and lets you charge now or pick the night's target yourself. PwMngt can steer the inverter itself (Growatt via Growatt Modbus, and Kostal) with the "Inverter control" switch, which is off by default.
*   **EV charging:** one or two Easee or Wallbox chargers -- charging on solar surplus, "Charge now", "Charge tonight" and a daily charge, placed in the cheapest night hours. A full charge can also run from midnight. The cars and the battery's grid charge share the main fuse. PwMngt steers the chargers with the "Charger control" switch, which is off by default.
*   **Cars:** add each car with its own battery size, daily target and default charger.
*   **Dashboard cards:** power flow, battery, battery plan, phase load, EV charger and settings cards, installed with the integration.

Still being tested or built:

*   Charging on solar surplus with "Charger control" on awaits a proper test in the spring.
*   The house battery's night plan doesn't yet take the cars' night charge into account.
*   Switching an Easee charger between Easee and Enkel Energi from PwMngt. While Enkel Energi operates the charger, PwMngt leaves it alone.

Not built yet (they can be picked in the setup wizard, but do nothing):

*   The Pool and PV Surplus segments.
