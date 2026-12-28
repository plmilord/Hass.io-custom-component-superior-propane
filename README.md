<span align="center">

<a href="https://github.com/plmilord/Hass.io-custom-component-superior-propane"><img src="https://raw.githubusercontent.com/plmilord/Hass.io-custom-component-superior-propane/master/brand/icon.png" width="150"></a>

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
[![GitHub release](https://img.shields.io/github/release/plmilord/Hass.io-custom-component-superior-propane.svg)](https://GitHub.com/plmilord/Hass.io-custom-component-superior-propane/releases/)
[![HA integration usage](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=integration%20usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.superior_propane.total)](https://analytics.home-assistant.io/custom_integrations.json)

# Home Assistant custom component - Superior Propane

</span>

A custom Home Assistant integration for monitoring **Superior Propane** tanks with automatic consumption tracking for the Energy Dashboard. Seamlessly integrate your propane tank monitoring with your smart home automation.

> **Compatible with Superior Propane's mySuperior customer portal** - Monitor your propane tanks directly in Home Assistant using the same data from your [mySuperior account](https://mysuperior.superiorpropane.com/account/individualLogin).

## About Superior Propane

[Superior Propane](https://mysuperior.superiorpropane.com/) has been serving customers since 1922 in Canada. Their **mySuperior** customer portal provides 24/7 access to:
- View fuel levels and tank percentages
- Schedule deliveries
- Manage your account
- Make payments
- Track delivery history

This integration brings all that tank monitoring data directly into your Home Assistant dashboard.

## Features

- **Multi-Tank Support**: Automatically discovers and monitors all tanks on your Superior Propane account, including tanks added later (no reload needed)
- **Multiple Accounts**: Each account is a separate integration entry with its own consumption history
- **Real-Time Monitoring**: Track tank level %, current volume, capacity, reading dates, and delivery history
- **Energy Dashboard Integration**: Built-in consumption tracking with proper `state_class: total_increasing` for Home Assistant's Energy Dashboard
- **Smart Analytics**: Monitor consumption rates, calculate days since last delivery, and track usage patterns
- **Native HA Integration**: No external scripts, automations, or additional hardware required
- **HACS Compatible**: Easy installation and automatic updates
- **Secure Authentication**: Uses your existing mySuperior portal credentials, with a re-authentication prompt if your password changes

## Tank Data Tracked

For each propane tank on your Superior Propane account, the integration provides:

### Key Indicators
- **Level** (%) - Current tank fill percentage according to the monitoring system
- **Current Volume** (L) - Exact volume currently in the tank in your unit system

### Delivery and Maintenance Information
- **Last SMART Tank Update** (timestamp) - Date and time of the last level measurement by Superior Propane
- **Last Delivery** (date) - Date of last propane delivery
- **Days Since Delivery** - Automatically calculated number of days since last refill
- **Delivery Scheduled** (on/off) - On while Superior Propane has a delivery scheduled for the tank
- **Scheduled Delivery Date** (date) - Date of the scheduled delivery, unknown when no order is pending
- **Estimated Next Fill** (date) - Next fill date forecast by Superior Propane from your usage

### Energy Dashboard Integration
- **Total Consumption (gas)** (m³) - Cumulative gas consumption with the "total_increasing" state class, to use in the Energy Dashboard
- **Total Consumption (liquid)** (L) - Same cumulative consumption in litres of liquid propane, the unit used on your invoices (the Energy Dashboard only accepts gas volumes such as m³ or ft³, not litres)
- **Consumption Rate** (L/h) - Average consumption rate between the last two SMART tank readings
- **Average Price (liquid)** (CAD/L) - Average price paid per litre for propane deliveries on your account
- **Average Price (gas)** (CAD/m³) - Same average price per m³ of gas, to use as the gas price in the Energy Dashboard

### Units

Volumes and the consumption rate follow the unit system selected in Home Assistant (**Settings → System → General**): with US customary, litres are shown as gallons, m³ as ft³ and L/h as gal/h. After changing the unit system, accept the offer to update the units of existing entities, then restart Home Assistant. A unit chosen by hand in an entity's settings always takes precedence. Home Assistant does not convert price units, so the integration converts the average prices itself: CAD/gal and CAD/ft³ with US customary, CAD/L and CAD/m³ with metric. They follow the unit system on the next update after it changes.

### Diagnostics
- **Data Quality** - Consistency check of the reported level and volume (`Good`, `inconsistent_values`, `invalid_level`, `invalid_tank_size`), with refill and consumption anomaly attributes

## What you need

- Home Assistant **2025.5** or newer
- Active Superior Propane account with propane service
- Registered [mySuperior account](https://mysuperior.superiorpropane.com/account/individualLogin)
- Email address and password for your mySuperior account

## Configuration options

These can be set when adding the integration and changed later under **Configure**:

- **Adaptive polling** (default on) - Learns when new SMART tank readings usually appear on the portal and only checks around that time. With a daily reading, this cuts connections from about 12 to about 5 per day. A reading that appears outside the expected window (rare) is picked up at the next scheduled check
- **Update interval** (seconds, default 7200) - With adaptive polling, how often the portal is checked while a new reading is expected; otherwise the fixed polling interval. Each sensor shows the next check in its `next_update` attribute
- **Include unmonitored tanks** - Also add tanks that are not on a delivery plan
- **Use dynamic consumption thresholds** (recommended) - Thresholds scale with tank size and the time between readings
- **Minimum / maximum consumption** (liters) - Fixed thresholds, only used when dynamic thresholds are disabled. Readings outside them are still recorded; high ones are flagged as anomalies

## Installation

You can install this integration via [HACS](#hacs) or [manually](#manual).

### HACS

Search for the Superior Propane integration and choose install. Reboot Home Assistant and configure the Superior Propane integration via the integrations page or press the blue button below.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=superior_propane)

### Manual

Copy the `custom_components/superior_propane` to your custom_components folder. Reboot Home Assistant and configure the Superior Propane integration via the integrations page or press the blue button below.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=superior_propane)

## Troubleshooting

When reporting a problem, please attach the diagnostics file: **Settings > Devices & services > Superior Propane > ⋮ > Download diagnostics**. Your email, password, address, customer number and tank serial numbers are removed from it automatically.

## Task List

### To do

- None at the moment

### Completed

- [x] Delivery sensors (scheduled delivery, estimated next fill) instead of a delivery switch: ordering from Home Assistant would place a paid order without reviewing the delivery date and payment card
- [x] Adjust refresh rates based on reading frequency (adaptive polling)
- [x] Convert gas consumption units from m³ to liters of liquid
- [x] Option to allow the addition of all tanks present on your account (supervised and unsupervised)
- [x] Validated proper operation when there is more than one tank in the customer account

## Inspiration / Credits

This integration is a fork of [Superior Plus Propane](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA) by Connor Gallopo and still contains portions of its code. The original project was started from the integration_blueprint template by Joakim Sørensen (@ludeeus). Both are used under the MIT License; their copyright notices are in the [LICENSE](LICENSE) file.
