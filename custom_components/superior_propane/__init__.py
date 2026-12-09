"""Custom integration to integrate Superior Propane with Home Assistant."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_loaded_integration

from .api import SuperiorPropaneApiClient
from .coordinator import STORAGE_VERSION, SuperiorPropaneDataUpdateCoordinator, storage_key
from .data import SuperiorPropaneData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from .data import SuperiorPropaneConfigEntry

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry) -> bool:
    """Set up Superior Propane integration from a config entry."""
    coordinator = SuperiorPropaneDataUpdateCoordinator(hass=hass, config_entry=entry)
    # Dedicated session (own cookie jar, shared HA connector). The client clears
    # its cookies and may recreate the session; it releases it with detach() on
    # unload or setup failure, hence auto_cleanup=False.
    client = SuperiorPropaneApiClient(
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        session_factory=lambda: async_create_clientsession(hass, auto_cleanup=False),
    )
    entry.runtime_data = SuperiorPropaneData(
        client=client,
        integration=async_get_loaded_integration(hass, entry.domain),
        coordinator=coordinator,
    )

    try:
        await coordinator.async_load_consumption_data()
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryAuthFailed as err:
        await client.async_close()
        raise ConfigEntryAuthFailed("Authentication failed during setup") from err
    except Exception as err:
        await client.async_close()
        raise ConfigEntryNotReady(f"Setup failed: {err}") from err

    entry.async_on_unload(client.async_close)
    # No update listener: the options flow and re-auth flow each schedule exactly
    # one reload themselves (a listener would reload a second time).
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry) -> None:
    """Delete this entry's consumption storage when the integration entry is removed."""
    await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()