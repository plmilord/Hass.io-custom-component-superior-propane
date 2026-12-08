"""Diagnostics support for Superior Propane.

Downloadable from Settings > Devices & services > Superior Propane > ⋮ >
Download diagnostics. Credentials and personal data are redacted so the file
can be attached to a GitHub issue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import SuperiorPropaneConfigEntry

# Config entry: the title and unique_id contain the account email
TO_REDACT_ENTRY = {CONF_USERNAME, CONF_PASSWORD, "title", "unique_id"}
# Tank data: personal or account-identifying fields
TO_REDACT_TANK = {"address", "customer_number", "tank_serial_number"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SuperiorPropaneConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data.coordinator
    data = coordinator.data or {}

    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT_ENTRY),
        "tanks": [
            async_redact_data(tank, TO_REDACT_TANK)
            for tank in data.get("tanks", [])
            if isinstance(tank, dict)
        ],
        "orders": data.get("orders", {}),
        "coordinator": coordinator.diagnostics(),
    }
