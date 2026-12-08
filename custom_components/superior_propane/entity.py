"""Base entity class for Superior Propane integration."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN
from .coordinator import SuperiorPropaneDataUpdateCoordinator


class SuperiorPropaneAccountEntity(CoordinatorEntity[SuperiorPropaneDataUpdateCoordinator]):
    """Base class for account-wide entities (e.g. prices from the order history)."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, entry_id: str) -> None:
        """Initialize an account entity, attached to one device per config entry."""
        super().__init__(coordinator)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"account_{entry_id}")},
            name="Superior Propane",
            manufacturer="Superior Propane",
            model="mySuperior account",
            entry_type=DeviceEntryType.SERVICE,
        )

    def _get_orders_value(self, key: str) -> float | None:
        orders = (self.coordinator.data or {}).get("orders") or {}
        return orders.get(key)


class SuperiorPropaneEntity(CoordinatorEntity[SuperiorPropaneDataUpdateCoordinator]):
    """Base entity class for Superior Propane sensors."""

    _attr_attribution = ATTRIBUTION
    # Entity names come from translations (entity.sensor.<translation_key>.name)
    # and are prefixed with the tank (device) name, e.g. "Cottage Level".
    _attr_has_entity_name = True

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize a Superior Propane entity."""
        super().__init__(coordinator)
        self._tank_id: str = tank_data["tank_id"]
        tank_name = tank_data.get("tank_name")
        if not tank_name or tank_name == "Unknown":
            tank_name = f"Propane tank {tank_data.get('tank_number', self._tank_id)}"
        self._tank_name: str = tank_name
        self._tank_size: str = tank_data["tank_size"]
        self._tank_serial_number: str = tank_data["tank_serial_number"]

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"tank_{self._tank_id}")},
            name=self._tank_name,
            manufacturer="Superior Propane",
            model=f"Propane Tank ({self._tank_size} L)",
            serial_number=self._tank_serial_number,
        )

    def _get_tank_data(self) -> dict[str, Any] | None:
        """Retrieve current tank data from coordinator by tank_id."""
        if not self.coordinator.data or "tanks" not in self.coordinator.data:
            return None

        # Optimization: Use dictionary lookup if tanks are indexed by tank_id
        tanks = self.coordinator.data.get("tanks", [])
        tank_dict = {tank.get("tank_id"): tank for tank in tanks if isinstance(tank, dict)}
        return tank_dict.get(self._tank_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs = super().extra_state_attributes or {}
        if self.coordinator.last_update_success:
            attrs["last_update"] = self.coordinator.last_successful_update_time.isoformat() if self.coordinator.last_successful_update_time else "Unknown"
        else:
            attrs["last_update"] = "Using stale data due to temporary API issue"
        next_update = self.coordinator.next_update_time
        attrs["next_update"] = next_update.isoformat() if next_update else "Unknown"
        return attrs