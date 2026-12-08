"""Sensor platform for Superior Propane."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfTime,
    UnitOfVolume,
)

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_INCLUDE_UNMONITORED, DOMAIN, LITERS_TO_CUBIC_METERS, LOGGER
from .entity import SuperiorPropaneAccountEntity, SuperiorPropaneEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from .coordinator import SuperiorPropaneDataUpdateCoordinator
    from .data import SuperiorPropaneConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up the sensor platform."""
    coordinator = entry.runtime_data.coordinator
    include_unmonitored = entry.data.get(CONF_INCLUDE_UNMONITORED, False)
    known_tank_ids: set[str] = set()

    # Average prices come from the account's order history: one pair per account,
    # on an account device, instead of an identical pair on every tank.
    _async_migrate_price_entities(hass, entry)
    async_add_entities(
        [
            SuperiorPropaneAveragePriceLiterSensor(coordinator, entry.entry_id),
            SuperiorPropaneAveragePriceCubicMeterSensor(coordinator, entry.entry_id),
        ]
    )

    @callback
    def _async_add_new_tanks() -> None:
        """Create sensors for tanks not seen yet (at setup, then after each update)."""
        if not coordinator.data or "tanks" not in coordinator.data:
            return

        entities: list[SensorEntity] = []
        for tank_data in coordinator.data["tanks"]:
            if not isinstance(tank_data, dict):
                continue

            tank_id = tank_data.get("tank_id")
            if not tank_id or tank_id == "Unknown":
                LOGGER.warning("Skipping tank without tank_id: %s", tank_data)
                continue
            if tank_id in known_tank_ids:
                continue

            is_on_delivery_plan = tank_data.get("is_on_delivery_plan", False)
            if not include_unmonitored and not is_on_delivery_plan:
                LOGGER.debug("Skipping unmonitored tank %s (%s) - not on delivery plan", tank_id, tank_data.get("tank_name", "Unknown"))
                continue

            known_tank_ids.add(tank_id)
            entities.extend(
                [
                    # Primary tank sensors
                    SuperiorPropaneLevelSensor(coordinator, tank_data),
                    SuperiorPropaneVolumeSensor(coordinator, tank_data),
                    # Information sensors
                    SuperiorPropaneLastSmartTankUpdateSensor(coordinator, tank_data),
                    SuperiorPropaneLastDeliverySensor(coordinator, tank_data),
                    SuperiorPropaneDaysSinceDeliverySensor(coordinator, tank_data),
                    # Consumption sensors for energy dashboard
                    SuperiorPropaneConsumptionTotalSensor(coordinator, tank_data),
                    SuperiorPropaneConsumptionRateSensor(coordinator, tank_data),
                    # Data quality sensor
                    SuperiorPropaneDataQualitySensor(coordinator, tank_data),
                ]
            )

        if entities:
            LOGGER.debug("Creating %d sensor entities", len(entities))
            async_add_entities(entities)

    _async_add_new_tanks()
    if not known_tank_ids:
        LOGGER.warning("No sensors created - check tank data validation")

    # Tanks added to the account later are picked up without reloading the integration
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_tanks))


PRICE_KEYS = ("average_price_liter", "average_price_m3")


def _account_unique_id(entry_id: str, key: str) -> str:
    return f"{DOMAIN}_{entry_id}_{key}"


@callback
def _async_migrate_price_entities(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry) -> None:
    """Move the per-tank average price entities (up to v2.3) to the account.

    The entity of the first tank keeps its entity_id (so an Energy Dashboard
    price set on it keeps working) and gets the account unique_id; the identical
    duplicates of the other tanks are removed.
    """
    ent_reg = er.async_get(hass)
    tanks = (entry.runtime_data.coordinator.data or {}).get("tanks", [])
    tank_order = [tank.get("tank_id") for tank in tanks if isinstance(tank, dict)]
    registered = er.async_entries_for_config_entry(ent_reg, entry.entry_id)

    for key in PRICE_KEYS:
        new_unique_id = _account_unique_id(entry.entry_id, key)
        old = [
            reg_entry
            for reg_entry in registered
            if reg_entry.domain == "sensor"
            and reg_entry.unique_id.endswith(f"_{key}")
            and reg_entry.unique_id != new_unique_id
        ]
        if not old:
            continue

        if ent_reg.async_get_entity_id("sensor", DOMAIN, new_unique_id) is None:

            def tank_rank(reg_entry: er.RegistryEntry) -> int:
                for index, tank_id in enumerate(tank_order):
                    if reg_entry.unique_id.endswith(f"_{tank_id}_{key}"):
                        return index
                return len(tank_order)

            old.sort(key=tank_rank)
            keep = old.pop(0)
            LOGGER.info("Moving %s to the account (unique_id %s)", keep.entity_id, new_unique_id)
            ent_reg.async_update_entity(keep.entity_id, new_unique_id=new_unique_id)

        for reg_entry in old:
            LOGGER.info("Removing duplicate per-tank price entity %s", reg_entry.entity_id)
            ent_reg.async_remove(reg_entry.entity_id)


class SuperiorPropaneLevelSensor(SuperiorPropaneEntity, SensorEntity):
    """Tank level percentage sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_level"
        self._attr_translation_key = "level"
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:gauge"

    @property
    def native_value(self) -> int | None:
        """Return the current tank level percentage."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        level_str = tank_data.get("level", "Unknown")
        if level_str == "Unknown":
            return None

        try:
            return int(float(level_str))
        except (ValueError, TypeError):
            return None


class SuperiorPropaneVolumeSensor(SuperiorPropaneEntity, SensorEntity):
    """Current volume sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_current_volume"
        self._attr_translation_key = "current_volume"
        self._attr_native_unit_of_measurement = UnitOfVolume.LITERS
        self._attr_device_class = SensorDeviceClass.VOLUME
        self._attr_state_class = None
        self._attr_icon = "mdi:propane-tank"

    @property
    def native_value(self) -> float | None:
        """Return the current volume in tank."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        volume_str = tank_data.get("current_volume", "Unknown")
        if volume_str == "Unknown":
            return None

        try:
            return float(volume_str)
        except (ValueError, TypeError):
            return None


class SuperiorPropaneLastSmartTankUpdateSensor(SuperiorPropaneEntity, SensorEntity):
    """Reading date sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_last_reading"
        self._attr_translation_key = "last_reading"
        self._attr_device_class = SensorDeviceClass.TIMESTAMP
        self._attr_icon = "mdi:calendar-clock"

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the last SMART tank reading."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        last_reading = tank_data.get("last_reading", "Unknown")
        if last_reading == "Unknown":
            return None

        # The site returns "YYYY-MM-DD HH:MM:SS" (or a bare date) without a time
        # zone: interpret it in Home Assistant's local time zone.
        text = str(last_reading).strip()
        parsed = dt_util.parse_datetime(text)
        if parsed is None and (day := dt_util.parse_date(text)) is not None:
            parsed = datetime.combine(day, time.min)
        if parsed is None:
            LOGGER.debug("Unrecognized last reading format for tank %s: %s", self._tank_id, text)
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
        return parsed


class SuperiorPropaneLastDeliverySensor(SuperiorPropaneEntity, SensorEntity):
    """Last delivery date sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_last_delivery"
        self._attr_translation_key = "last_delivery"
        self._attr_device_class = SensorDeviceClass.DATE
        self._attr_icon = "mdi:truck-delivery"

    @property
    def native_value(self) -> date | None:
        """Return the last delivery date."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        delivery_date = tank_data.get("last_delivery", "Unknown")
        if delivery_date == "Unknown":
            return None
        return dt_util.parse_date(str(delivery_date))


class SuperiorPropaneDaysSinceDeliverySensor(SuperiorPropaneEntity, SensorEntity):
    """Days since last delivery sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_days_since_delivery"
        self._attr_translation_key = "days_since_delivery"
        self._attr_native_unit_of_measurement = UnitOfTime.DAYS
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:calendar-today"

    @property
    def native_value(self) -> int | None:
        """Return days since last delivery."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        days_since = tank_data.get("days_since_delivery", "Unknown")
        if days_since == "Unknown":
            return None

        try:
            return int(days_since)
        except (ValueError, TypeError):
            return None


class SuperiorPropaneConsumptionTotalSensor(SuperiorPropaneEntity, SensorEntity):
    """Total consumption sensor for energy dashboard."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_consumption_total"
        self._attr_translation_key = "consumption_total"
        self._attr_native_unit_of_measurement = "m³"
        self._attr_device_class = SensorDeviceClass.GAS
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        self._attr_icon = "mdi:fire"

    @property
    def native_value(self) -> float | None:
        """Return total consumption in cubic meters."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        # None (unknown) rather than 0.0 when no total is available: a drop to 0
        # would be seen as a meter reset and double-count in the Energy Dashboard.
        return tank_data.get("consumption_total")


class SuperiorPropaneConsumptionRateSensor(SuperiorPropaneEntity, SensorEntity):
    """Consumption rate sensor showing current hourly usage (informational only).

    Note: This sensor is NOT used by the Energy Dashboard. The Energy Dashboard
    calculates its own rates from the Total Consumption sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_consumption_rate"
        self._attr_translation_key = "consumption_rate"
        self._attr_native_unit_of_measurement = "L/h"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:speedometer"

    @property
    def native_value(self) -> float | None:
        """Return consumption rate in liters per hour."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        # Convert from m³/h to L/h
        rate_m3_h = tank_data.get("consumption_rate", 0.0)
        return round(rate_m3_h / LITERS_TO_CUBIC_METERS, 2)


class SuperiorPropaneDataQualitySensor(SuperiorPropaneEntity, SensorEntity):
    """Data quality indicator sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_data_quality"
        self._attr_translation_key = "data_quality"
        self._attr_state_class = None
        self._attr_icon = "mdi:shield-check"

    @property
    def native_value(self) -> str | None:
        """Return the data quality status."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        quality = tank_data.get("data_quality", "Unknown")
        return quality

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional attributes."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return {}

        attrs = dict(super().extra_state_attributes or {})
        if tank_data.get("consumption_anomaly"):
            attrs["consumption_anomaly"] = True
            attrs["anomaly_reason"] = "Consumption exceeded expected threshold"
        if tank_data.get("refill_detected"):
            attrs["refill_detected"] = True
            attrs["refill_reason"] = "Tank level increased since last reading"

        return attrs

    @property
    def icon(self) -> str:
        """Return dynamic icon based on quality."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return "mdi:shield-off"

        # Values set by SuperiorPropaneDataUpdateCoordinator._validate_tank_data
        quality = tank_data.get("data_quality", "Unknown")
        if quality == "Good":
            return "mdi:shield-check"
        if quality == "inconsistent_values":
            return "mdi:shield-alert"
        if quality in ("invalid_level", "invalid_tank_size"):
            return "mdi:shield-off"
        return "mdi:shield-outline"


class SuperiorPropaneAveragePriceLiterSensor(SuperiorPropaneAccountEntity, SensorEntity):
    """Average price paid per liter over the account's order history (CAD).

    Superior Propane bills in Canadian dollars, so the unit is CAD whatever
    currency Home Assistant is set to.
    """

    _attr_translation_key = "average_price_liter"
    _attr_native_unit_of_measurement = "CAD/L"
    _attr_icon = "mdi:cash-multiple"
    _attr_suggested_display_precision = 3

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = _account_unique_id(entry_id, "average_price_liter")

    @property
    def native_value(self) -> float | None:
        """Return the average price per liter."""
        price = self._get_orders_value("average_price_liter")
        return round(price, 3) if price is not None else None


class SuperiorPropaneAveragePriceCubicMeterSensor(SuperiorPropaneAccountEntity, SensorEntity):
    """Average price paid per m³ (CAD), usable as the gas price in the Energy Dashboard."""

    _attr_translation_key = "average_price_m3"
    _attr_native_unit_of_measurement = "CAD/m³"
    _attr_icon = "mdi:cash-multiple"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = _account_unique_id(entry_id, "average_price_m3")

    @property
    def native_value(self) -> float | None:
        """Return the average price per cubic meter."""
        price = self._get_orders_value("average_price_m3")
        return round(price, 2) if price is not None else None
