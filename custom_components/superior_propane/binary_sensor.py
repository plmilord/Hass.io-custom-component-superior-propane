"""Binary sensor platform for Superior Propane."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import callback

from .const import CONF_INCLUDE_UNMONITORED, DOMAIN
from .entity import SuperiorPropaneEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .coordinator import SuperiorPropaneDataUpdateCoordinator
    from .data import SuperiorPropaneConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up the binary sensor platform."""
    coordinator = entry.runtime_data.coordinator
    include_unmonitored = entry.data.get(CONF_INCLUDE_UNMONITORED, False)
    known_tank_ids: set[str] = set()

    @callback
    def _async_add_new_tanks() -> None:
        """Create binary sensors for tanks not seen yet (same filter as the sensor platform)."""
        if not coordinator.data or "tanks" not in coordinator.data:
            return

        entities: list[BinarySensorEntity] = []
        for tank_data in coordinator.data["tanks"]:
            if not isinstance(tank_data, dict):
                continue
            tank_id = tank_data.get("tank_id")
            if not tank_id or tank_id == "Unknown" or tank_id in known_tank_ids:
                continue
            if not include_unmonitored and not tank_data.get("is_on_delivery_plan", False):
                continue

            known_tank_ids.add(tank_id)
            entities.append(SuperiorPropaneDeliveryScheduledBinarySensor(coordinator, tank_data))

        if entities:
            async_add_entities(entities)

    _async_add_new_tanks()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_tanks))


class SuperiorPropaneDeliveryScheduledBinarySensor(SuperiorPropaneEntity, BinarySensorEntity):
    """On while Superior has a delivery scheduled for the tank."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_delivery_scheduled"
        self._attr_translation_key = "delivery_scheduled"

    @property
    def is_on(self) -> bool | None:
        """Return True when a delivery date is set by Superior."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None
        return tank_data.get("delivery_date", "Unknown") != "Unknown"

    @property
    def icon(self) -> str:
        """Return a truck icon that reflects the state."""
        return "mdi:truck-check" if self.is_on else "mdi:truck-outline"
