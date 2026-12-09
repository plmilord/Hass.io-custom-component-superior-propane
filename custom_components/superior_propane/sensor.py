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
    UnitOfVolumeFlowRate,
)

from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .const import (
    CONF_INCLUDE_UNMONITORED,
    CURRENCY_PER_CUBIC_FOOT,
    CURRENCY_PER_CUBIC_METER,
    CURRENCY_PER_GALLON,
    CURRENCY_PER_LITER,
    DOMAIN,
    LITERS_TO_CUBIC_METERS,
    LOGGER,
)
from .entity import SuperiorPropaneEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from .coordinator import SuperiorPropaneDataUpdateCoordinator
    from .data import SuperiorPropaneConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: SuperiorPropaneConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Set up the sensor platform."""
    coordinator = entry.runtime_data.coordinator
    include_unmonitored = entry.data.get(CONF_INCLUDE_UNMONITORED, False)
    known_tank_ids: set[str] = set()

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
                    SuperiorPropaneScheduledDeliverySensor(coordinator, tank_data),
                    SuperiorPropaneNextFillSensor(coordinator, tank_data),
                    # Consumption sensors for energy dashboard
                    SuperiorPropaneConsumptionTotalSensor(coordinator, tank_data),
                    SuperiorPropaneConsumptionTotalLiquidSensor(coordinator, tank_data),
                    SuperiorPropaneConsumptionRateSensor(coordinator, tank_data),
                    SuperiorPropaneAveragePriceLiterSensor(coordinator, tank_data),
                    SuperiorPropaneAveragePriceCubicMeterSensor(coordinator, tank_data),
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
        self._attr_suggested_display_precision = 0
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


class SuperiorPropaneDateSensor(SuperiorPropaneEntity, SensorEntity):
    """Base for date sensors read from a "YYYY-MM-DD" tank field."""

    _data_key: str

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_{self._data_key}"
        self._attr_translation_key = self._data_key
        self._attr_device_class = SensorDeviceClass.DATE

    @property
    def native_value(self) -> date | None:
        """Return the date, or None when Superior has none."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        value = tank_data.get(self._data_key, "Unknown")
        if value == "Unknown":
            return None
        return dt_util.parse_date(str(value))


class SuperiorPropaneScheduledDeliverySensor(SuperiorPropaneDateSensor):
    """Date of the delivery scheduled by Superior (unknown when no order is pending)."""

    _data_key = "delivery_date"
    _attr_icon = "mdi:truck-fast"


class SuperiorPropaneNextFillSensor(SuperiorPropaneDateSensor):
    """Next fill date forecast by Superior from the tank usage."""

    _data_key = "next_fill"
    _attr_icon = "mdi:calendar-arrow-right"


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
        self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
        self._attr_device_class = SensorDeviceClass.GAS
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        self._attr_suggested_display_precision = 2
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


class SuperiorPropaneConsumptionTotalLiquidSensor(SuperiorPropaneEntity, SensorEntity):
    """Total consumption as liquid propane (litres), the unit used on invoices.

    Not usable in the Energy Dashboard, which only accepts gas volumes (m³, ft³,
    CCF) or energy. Device class VOLUME (not GAS) so that Home Assistant converts
    it to gallons, not to cubic feet of gas, with the US customary unit system."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_consumption_total_liquid"
        self._attr_translation_key = "consumption_total_liquid"
        self._attr_native_unit_of_measurement = UnitOfVolume.LITERS
        self._attr_device_class = SensorDeviceClass.VOLUME
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        self._attr_suggested_display_precision = 1
        self._attr_icon = "mdi:propane-tank-outline"

    @property
    def native_value(self) -> float | None:
        """Return total consumption in litres of liquid propane."""
        tank_data = self._get_tank_data()
        if not tank_data:
            return None

        # Derived from the gas total, so it follows the same rules (None, not 0.0)
        total_m3 = tank_data.get("consumption_total")
        if total_m3 is None:
            return None
        return round(total_m3 / LITERS_TO_CUBIC_METERS, 2)


class SuperiorPropaneConsumptionRateSensor(SuperiorPropaneEntity, SensorEntity):
    """Consumption rate sensor showing current hourly usage (informational only).

    Note: This sensor is NOT used by the Energy Dashboard. The Energy Dashboard
    calculates its own rates from the Total Consumption sensor."""

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_consumption_rate"
        self._attr_translation_key = "consumption_rate"
        self._attr_native_unit_of_measurement = UnitOfVolumeFlowRate.LITERS_PER_HOUR
        self._attr_device_class = SensorDeviceClass.VOLUME_FLOW_RATE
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


class SuperiorPropaneAveragePriceSensor(SuperiorPropaneEntity, SensorEntity):
    """Base for average price sensors, in the volume unit of the Home Assistant unit system.

    Home Assistant never converts price units (there is no "price per volume" device
    class), so the conversion is done here. The unit follows the unit system on the
    next update after it changes."""

    _price_key: str
    _attr_state_class = None
    _attr_icon = "mdi:cash-multiple"
    _attr_suggested_display_precision = 3

    def __init__(self, coordinator: SuperiorPropaneDataUpdateCoordinator, tank_data: dict[str, Any]) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank_data)
        self._attr_unique_id = f"{DOMAIN}_{tank_data['customer_number']}_{tank_data['tank_id']}_{self._price_key}"
        self._attr_translation_key = self._price_key

    @property
    def _us_customary(self) -> bool:
        """Return True when Home Assistant uses the US customary unit system."""
        return self.hass is not None and self.hass.config.units is US_CUSTOMARY_SYSTEM

    def _orders_value(self, key: str) -> float | None:
        """Return a value from the orders totals, or None."""
        orders_data = self.coordinator.data.get("orders") if self.coordinator.data else None
        if not orders_data:
            return None
        return orders_data.get(key)


class SuperiorPropaneAveragePriceLiterSensor(SuperiorPropaneAveragePriceSensor):
    """Average price of liquid propane: CAD/L, or CAD/gal with US customary units."""

    _price_key = "average_price_liter"

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the price unit for the unit system."""
        return CURRENCY_PER_GALLON if self._us_customary else CURRENCY_PER_LITER

    @property
    def native_value(self) -> float | None:
        """Return the average price per litre, or per gallon."""
        price = self._orders_value("average_price_liter")
        if price is None:
            return None
        if self._us_customary:
            price *= VolumeConverter.convert(1, UnitOfVolume.GALLONS, UnitOfVolume.LITERS)
        return round(price, 3)


class SuperiorPropaneAveragePriceCubicMeterSensor(SuperiorPropaneAveragePriceSensor):
    """Average price of propane gas: CAD/m³, or CAD/ft³ with US customary units (Energy Dashboard)."""

    _price_key = "average_price_m3"

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the price unit for the unit system."""
        return CURRENCY_PER_CUBIC_FOOT if self._us_customary else CURRENCY_PER_CUBIC_METER

    @property
    def native_value(self) -> float | None:
        """Return the average price per cubic meter, or per cubic foot."""
        if not self._us_customary:
            price = self._orders_value("average_price_m3")
            return None if price is None else round(price, 2)

        # From the more precise litre price: the m³ price is already rounded to 2 decimals
        price_liter = self._orders_value("average_price_liter")
        if price_liter is None:
            return None
        price_m3 = price_liter / LITERS_TO_CUBIC_METERS
        return round(price_m3 * VolumeConverter.convert(1, UnitOfVolume.CUBIC_FEET, UnitOfVolume.CUBIC_METERS), 4)
