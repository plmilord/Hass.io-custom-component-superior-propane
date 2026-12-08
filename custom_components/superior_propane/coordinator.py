"""DataUpdateCoordinator for Superior Propane."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    SuperiorPropaneApiClientCommunicationError,
    SuperiorPropaneApiClientAuthenticationError,
    SuperiorPropaneApiClientError,
    SuperiorPropaneApiClientInvalidCredentialsError,
)
from .const import (
    ABSOLUTE_MAX_CONSUMPTION,
    ABSOLUTE_MIN_CONSUMPTION,
    CONF_ADAPTIVE_POLLING,
    DATA_VALIDATION_TOLERANCE,
    DEFAULT_MAX_CONSUMPTION_LITERS,
    DEFAULT_MIN_CONSUMPTION_LITERS,
    LITERS_TO_CUBIC_METERS,
    LOGGER,
    MAX_CONSUMPTION_PERCENTAGE,
    MIN_CONSUMPTION_PERCENTAGE,
    PERCENT_MULTIPLIER,
    RETRY_INTERVAL,
    SECONDS_PER_HOUR,
    TANK_SIZE_MAX,
    TANK_SIZE_MIN,
)
from .polling import MAX_DETECTIONS, expected_interval, next_poll_delay

STORAGE_VERSION = 1
# Up to v2.1 every config entry shared this single file, so two accounts
# overwrote each other's totals. It is read to migrate data, then deleted once
# every entry has its own file.
LEGACY_STORAGE_KEY = "superior_propane_consumption"


def storage_key(entry_id: str) -> str:
    """Return the storage key of one config entry."""
    return f"{LEGACY_STORAGE_KEY}_{entry_id}"

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import SuperiorPropaneConfigEntry


class SuperiorPropaneDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    config_entry: SuperiorPropaneConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: SuperiorPropaneConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            name="Superior Propane",
            update_interval=timedelta(
                seconds=config_entry.data.get("update_interval", 7200)
            ),
        )
        self._normal_interval = timedelta(seconds=config_entry.data.get("update_interval", 7200))
        self._retry_interval = timedelta(seconds=RETRY_INTERVAL)
        self.update_interval = self._normal_interval  # Start with normal interval
        self.orders_data: dict[str, Any] = {}
        self.config_entry = config_entry
        self._previous_readings: dict[str, float] = {}
        self._consumption_totals: dict[str, float] = {}
        self._consumption_rates: dict[str, float] = {}  # m³/h, per tank
        self._last_change: dict[str, dict[str, Any]] = {}  # {"volume", "time"} of the last volume change
        self._store = Store(hass, STORAGE_VERSION, storage_key(config_entry.entry_id))
        self._data_quality_flags: dict[str, str] = {}
        self._use_dynamic_thresholds = config_entry.data.get("adaptive_thresholds", True)
        self._min_threshold_override = config_entry.data.get("min_consumption_threshold")
        self._max_threshold_override = config_entry.data.get("max_consumption_threshold")
        self.last_successful_update_time: datetime | None = None
        # Adaptive polling (see polling.py)
        self._adaptive_polling = config_entry.data.get(CONF_ADAPTIVE_POLLING, True)
        self._reading_detections: dict[str, list[str]] = {}  # per tank: ISO times new readings appeared
        self._last_reading_values: dict[str, str] = {}  # per tank: last seen "last_reading" value
        self._last_poll: datetime | None = None  # last successful poll (persisted)
        self._last_attempt: datetime | None = None  # start of the last update attempt

    @property
    def next_update_time(self) -> datetime | None:
        """Approximate time of the next scheduled poll (success, retry or maintenance)."""
        if self._last_attempt is None or self.update_interval is None:
            return None
        return self._last_attempt + self.update_interval

    def _track_new_readings(self, tanks_data: list[dict[str, Any]], now: datetime) -> None:
        """Record when each tank's SMART reading changed since the previous poll.

        The new reading appeared sometime after the previous poll, which still saw
        the old one. That previous poll time is recorded: it is the earliest possible
        appearance, so the next polling window never opens too late.
        """
        appeared_after = self._last_poll or now
        for tank in tanks_data:
            tank_id = tank.get("tank_id")
            value = tank.get("last_reading")
            if not tank_id or value in (None, "Unknown"):
                continue
            value = str(value)
            known = self._last_reading_values.get(tank_id)
            if known is not None and value != known:
                history = self._reading_detections.setdefault(tank_id, [])
                history.append(appeared_after.isoformat())
                del history[:-MAX_DETECTIONS]
                LOGGER.debug("Tank %s has a new SMART reading (%s)", tank_id, value)
            self._last_reading_values[tank_id] = value
        self._last_poll = now

    def _next_poll_interval(self, now: datetime) -> timedelta:
        """Return the delay until the next poll after a successful update."""
        if not self._adaptive_polling:
            return self._normal_interval

        delays = []
        for history in self._reading_detections.values():
            try:
                detections = [datetime.fromisoformat(t) for t in history]
            except (TypeError, ValueError):
                continue
            if expected_interval(detections) is None:
                continue  # not enough history for this tank yet
            delays.append(next_poll_delay(now, detections, self._normal_interval))

        # The earliest tank decides; without any history, poll at the configured interval
        return min(delays) if delays else self._normal_interval

    def diagnostics(self) -> dict[str, Any]:
        """Return internal state for the diagnostics download (no credentials)."""

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "update_interval": str(self.update_interval),
            "normal_interval": str(self._normal_interval),
            "adaptive_polling": self._adaptive_polling,
            "last_update_success": self.last_update_success,
            "last_successful_update_time": iso(self.last_successful_update_time),
            "next_update_time": iso(self.next_update_time),
            "last_poll": iso(self._last_poll),
            "reading_detections": self._reading_detections,
            "last_reading_values": self._last_reading_values,
            "consumption_totals": self._consumption_totals,
            "consumption_rates": self._consumption_rates,
            "previous_readings": self._previous_readings,
            "last_change": self._last_change,
            "data_quality_flags": self._data_quality_flags,
            "dynamic_thresholds": self._use_dynamic_thresholds,
            "min_threshold": self._min_threshold_override,
            "max_threshold": self._max_threshold_override,
        }

    async def async_load_consumption_data(self) -> None:
        """Load consumption data from storage."""
        stored_data = await self._store.async_load()
        legacy_store = Store(self.hass, STORAGE_VERSION, LEGACY_STORAGE_KEY)
        legacy_data = await legacy_store.async_load()
        migrated = False
        if not stored_data and legacy_data:
            # First start since per-entry storage: migrate from the shared legacy file.
            # Values are keyed by tank id, so each entry only ever uses its own tanks.
            LOGGER.info("Migrating consumption data from shared storage to this entry's storage")
            stored_data = legacy_data
            migrated = True
        if stored_data:
            self._consumption_totals = stored_data.get("consumption_totals", {})
            self._previous_readings = stored_data.get("previous_readings", {})
            self._consumption_rates = stored_data.get("consumption_rates", {})
            self._last_change = stored_data.get("last_change", {})
            self._reading_detections = stored_data.get("reading_detections", {})
            self._last_reading_values = stored_data.get("last_reading_values", {})
            try:
                last_poll = stored_data.get("last_poll")
                self._last_poll = datetime.fromisoformat(last_poll) if last_poll else None
            except (TypeError, ValueError):
                self._last_poll = None
            LOGGER.debug("Loaded consumption data: %s", self._consumption_totals)

        if legacy_data:
            if migrated:
                await self.async_save_consumption_data()  # this entry now has its own file
            await self._async_remove_legacy_storage_if_unused(legacy_store)

    async def _async_remove_legacy_storage_if_unused(self, legacy_store: Store) -> None:
        """Delete the shared legacy file once every entry has its own storage file."""
        for entry in self.hass.config_entries.async_entries(self.config_entry.domain):
            if not await Store(self.hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_load():
                return  # this entry has not migrated yet (e.g. not set up so far)
        LOGGER.info("All entries use their own storage: removing the shared legacy file")
        await legacy_store.async_remove()

    async def async_save_consumption_data(self) -> None:
        """Save consumption data to storage."""
        data = {
            "version": STORAGE_VERSION,
            "consumption_totals": self._consumption_totals,
            "previous_readings": self._previous_readings,
            "consumption_rates": self._consumption_rates,
            "last_change": self._last_change,
            "reading_detections": self._reading_detections,
            "last_reading_values": self._last_reading_values,
            "last_poll": self._last_poll.isoformat() if self._last_poll else None,
            "last_updated": datetime.now(UTC).isoformat(),
        }
        await self._store.async_save(data)
        LOGGER.debug("Saved consumption data: %s", self._consumption_totals)

    def _calculate_dynamic_thresholds(self, tank_size: float, elapsed_hours: float) -> tuple[float, float]:
        """Return (min, max) consumption thresholds in liters for the elapsed period.

        As documented in the options, the configured min/max values are only used
        when dynamic thresholds are disabled. The config flow always stores them,
        so they must not take precedence over the dynamic calculation.
        """
        if not self._use_dynamic_thresholds:
            return (
                self._min_threshold_override
                if self._min_threshold_override is not None
                else DEFAULT_MIN_CONSUMPTION_LITERS,
                self._max_threshold_override
                if self._max_threshold_override is not None
                else DEFAULT_MAX_CONSUMPTION_LITERS,
            )

        # Dynamic calculation based on tank size and the time actually elapsed
        min_consumption = tank_size * MIN_CONSUMPTION_PERCENTAGE * elapsed_hours
        max_consumption = tank_size * MAX_CONSUMPTION_PERCENTAGE * elapsed_hours

        # Apply absolute bounds for safety
        min_consumption = max(ABSOLUTE_MIN_CONSUMPTION, min_consumption)
        max_consumption = min(ABSOLUTE_MAX_CONSUMPTION, max_consumption)

        return min_consumption, max_consumption

    def _validate_tank_data(self, tank: dict[str, Any]) -> bool:
        """Validate tank data consistency and set quality flags."""
        tank_id = tank.get("tank_id", "Unknown")

        # Validate tank size
        try:
            tank_size = float(tank.get("tank_size", 0))
            if not (TANK_SIZE_MIN <= tank_size <= TANK_SIZE_MAX):
                LOGGER.warning("Tank %s has unrealistic size: %s liters", tank_id, tank_size)
                self._data_quality_flags[tank_id] = "invalid_tank_size"
                return False
        except (ValueError, TypeError):
            self._data_quality_flags[tank_id] = "invalid_tank_size"
            return False

        # Validate level percentage
        try:
            level = float(tank.get("level", -1))
            if not (0 <= level <= 100):
                LOGGER.warning("Tank %s has invalid level: %s%%", tank_id, level)
                self._data_quality_flags[tank_id] = "invalid_level"
                return False
        except (ValueError, TypeError):
            self._data_quality_flags[tank_id] = "invalid_level"
            return False

        # Validate consistency between level% and liters
        try:
            current_volume = float(tank.get("current_volume", 0))
            expected_liters = ((level * tank_size) / PERCENT_MULTIPLIER if tank_size > 0 else 0)

            if tank_size > 0 and expected_liters > 0:
                variance = abs(current_volume - expected_liters) / expected_liters
                if variance > DATA_VALIDATION_TOLERANCE:
                    LOGGER.warning(
                        "Tank %s inconsistent data: %.2f liters vs expected %.2f (%.2f%%) - variance %.2f%%",
                        tank_id,
                        current_volume,
                        expected_liters,
                        level,
                        variance * 100,
                    )
                    self._data_quality_flags[tank_id] = "inconsistent_values"
                    return False
        except (ValueError, TypeError, ZeroDivisionError):
            self._data_quality_flags[tank_id] = "inconsistent_values"
            return False

        # If all checks pass
        self._data_quality_flags[tank_id] = "Good"
        return True

    def _process_tank_consumption(self, tank: dict[str, Any]) -> None:
        """Process tank data for consumption calculation."""
        tank_id = tank.get("tank_id", "Unknown")

        # Always expose the stored running total, even when this reading is skipped.
        # The Total Consumption sensor is TOTAL_INCREASING: if it ever reported 0 and
        # then the real total again, Home Assistant would treat it as a meter reset
        # and count the whole total a second time in the Energy Dashboard.
        if tank_id in self._consumption_totals:
            tank["consumption_total"] = self._consumption_totals[tank_id]

        if not self._validate_tank_data(tank):
            tank["data_quality"] = self._data_quality_flags.get(tank_id, "Unknown")
            LOGGER.warning("Skipping consumption calculation for tank %s due to invalid data", tank_id)
            return

        try:
            current_volume = float(tank.get("current_volume", 0))
            tank_size = float(tank.get("tank_size", 0))
        except (ValueError, TypeError):
            LOGGER.warning("Invalid volume or size for tank %s, skipping consumption", tank_id)
            return

        # SMART tank readings change less often than we poll, and the poll interval
        # varies (retry interval after errors). Measure the time actually elapsed
        # since the volume last changed instead of assuming one update interval.
        now = datetime.now(UTC)
        last_change = self._last_change.get(tank_id)
        elapsed_hours: float | None = None
        if last_change:
            try:
                last_change_time = datetime.fromisoformat(last_change["time"])
                elapsed_hours = (now - last_change_time).total_seconds() / SECONDS_PER_HOUR
            except (KeyError, TypeError, ValueError):
                elapsed_hours = None
        threshold_hours = (
            elapsed_hours
            if elapsed_hours and elapsed_hours > 0
            else self._normal_interval.total_seconds() / SECONDS_PER_HOUR
        )
        min_threshold, max_threshold = self._calculate_dynamic_thresholds(tank_size, threshold_hours)

        previous_liters = self._previous_readings.get(tank_id, current_volume)
        consumption_liters = previous_liters - current_volume

        tank["refill_detected"] = False
        tank["consumption_anomaly"] = False

        # Handle potential refill (increase in level)
        if consumption_liters < 0:
            tank["refill_detected"] = True
            try:
                LOGGER.debug(
                    "Tank %s refilled: %.2f%% (%.2f L) -> %.2f%% (%.2f L)",
                    tank_id,
                    (previous_liters / tank_size) * PERCENT_MULTIPLIER,
                    previous_liters,
                    (current_volume / tank_size) * PERCENT_MULTIPLIER,
                    current_volume,
                )
            except (ZeroDivisionError, ArithmeticError):
                LOGGER.debug(
                    "Tank %s was refilled: %.2f -> %.2f liters",
                    tank_id,
                    previous_liters,
                    current_volume,
                )

        # Check against dynamic thresholds
        elif consumption_liters > 0:
            # Convert liters to cubic meters and add to total
            consumption_m3 = consumption_liters * LITERS_TO_CUBIC_METERS

            if tank_id not in self._consumption_totals:
                self._consumption_totals[tank_id] = 0.0

            # Log based on threshold validation
            if consumption_liters < min_threshold:
                LOGGER.debug(
                    "Tank %s low consumption: %.3f liters (%.4f m³) [below threshold: %.3f]",
                    tank_id,
                    consumption_liters,
                    consumption_m3,
                    min_threshold,
                )
                # Still record it for accuracy
                self._consumption_totals[tank_id] += consumption_m3
            elif consumption_liters > max_threshold:
                LOGGER.warning(
                    "Tank %s high consumption: %.2f liters (%.3f m³) [above threshold: %.2f] - recording with anomaly flag",
                    tank_id,
                    consumption_liters,
                    consumption_m3,
                    max_threshold,
                )
                # Record but flag as anomaly
                self._consumption_totals[tank_id] += consumption_m3
                tank["consumption_anomaly"] = True
            else:
                # Normal consumption
                self._consumption_totals[tank_id] += consumption_m3
                LOGGER.debug(
                    "Tank %s consumed %.2f liters (%.3f m³). Total: %.3f m³",
                    tank_id,
                    consumption_liters,
                    consumption_m3,
                    self._consumption_totals[tank_id],
                )

        # Update previous reading
        self._previous_readings[tank_id] = current_volume

        # Add consumption total to tank data for Energy Dashboard
        # This is the TOTAL_INCREASING value that Home Assistant uses
        tank["consumption_total"] = self._consumption_totals.get(tank_id, 0.0)

        # Average consumption rate between the last two volume changes (informational,
        # not used by the Energy Dashboard). It is only recomputed when the volume
        # changes and held in between, so it no longer drops to 0 on polls where the
        # SMART tank has not reported, nor spikes when the retry interval is active.
        if consumption_liters != 0 or last_change is None:
            if consumption_liters > 0 and elapsed_hours and elapsed_hours > 0:
                self._consumption_rates[tank_id] = round(
                    consumption_liters * LITERS_TO_CUBIC_METERS / elapsed_hours, 4
                )
            # A refill says nothing about usage: keep the previous rate
            self._last_change[tank_id] = {"volume": current_volume, "time": now.isoformat()}

        tank["consumption_rate"] = self._consumption_rates.get(tank_id, 0.0)

        # Add data quality indicator
        tank["data_quality"] = self._data_quality_flags.get(tank_id, "Unknown")

        # Calculate days since last delivery
        last_delivery = tank.get("last_delivery", "Unknown")
        if last_delivery != "Unknown":
            try:
                delivery_date = datetime.strptime(last_delivery, "%Y-%m-%d").replace(tzinfo=UTC)
                current_date = datetime.now(UTC)
                days_since = (current_date - delivery_date).days
                tank["days_since_delivery"] = days_since
            except (ValueError, TypeError):
                tank["days_since_delivery"] = "Unknown"
        else:
            tank["days_since_delivery"] = "Unknown"

    async def _async_update_data(self) -> dict[str, Any]:
        """Update data via library."""
        self._last_attempt = datetime.now(UTC)
        try:
            tanks_data, orders_totals = await self.config_entry.runtime_data.client.async_get_all_data()

            # Process each tank for consumption tracking
            for tank in tanks_data:
                try:
                    self._process_tank_consumption(tank)
                    tank_id = tank.get("tank_id")
                    if tank_id and self._data_quality_flags.get(tank_id) != "Good":
                        LOGGER.debug("Tank %s data quality: %s", tank_id, self._data_quality_flags.get(tank_id, "Unknown"))
                except Exception as processing_error:
                    LOGGER.warning("Error processing tank data: %s", processing_error, exc_info=True)

            # Process orders totals (account-wide)
            total_litres = int(orders_totals.get("total_litres", 0))
            total_cost = round(float(orders_totals.get("total_cost", 0.0)), 2)
            total_m3 = round(total_litres * LITERS_TO_CUBIC_METERS, 2) if total_litres > 0 else 0.0

            # Calculate the price per m³ for the Energy Dashboard
            average_price_per_m3 = round(total_cost / total_m3, 2) if total_m3 > 0 else 0.0

            # Calculate the price per liter for display
            average_price_per_liter = round(total_cost / total_litres, 4) if total_litres > 0 else 0.0

            self.orders_data = {
                "total_litres": total_litres,
                "total_cost": total_cost,
                "average_price_m3": average_price_per_m3,
                "average_price_liter": average_price_per_liter
            }

            # Learn when SMART readings appear, then pick the next poll time
            now = datetime.now(UTC)
            self._track_new_readings(tanks_data, now)
            self.update_interval = self._next_poll_interval(now)
            self._last_attempt = now  # next poll is scheduled from the end of this update

            # Save consumption data...
            await self.async_save_consumption_data()

            self.last_successful_update_time = now
            LOGGER.debug("Update successful, next poll in %s", self.update_interval)

            return {
                "tanks": tanks_data,
                "orders": self.orders_data
            }

        except SuperiorPropaneApiClientInvalidCredentialsError as exception:
            # The site rejected the username/password: start Home Assistant's re-auth flow
            self.update_interval = self._normal_interval
            raise ConfigEntryAuthFailed(f"Invalid credentials: {exception}") from exception

        except SuperiorPropaneApiClientAuthenticationError as exception:
            self.update_interval = self._retry_interval
            LOGGER.debug("Session expired, switching to retry interval: %s", self.update_interval)
            raise UpdateFailed(f"API authentication error: {exception}") from exception

        except SuperiorPropaneApiClientCommunicationError as exception:
            if "maintenance" in str(exception).lower():
                self.update_interval = timedelta(hours=1)
                LOGGER.debug("Site under maintenance, switching to retry interval: %s", self.update_interval)
            else:
                self.update_interval = self._retry_interval
                LOGGER.debug("Temporary API issue, switching to retry interval: %s", self.update_interval)
            if self.data:
                return self.data
            else:
                raise UpdateFailed(f"API communication error: {exception}") from exception

        except SuperiorPropaneApiClientError as exception:
            self.update_interval = self._retry_interval
            LOGGER.debug("Temporary API issue, switching to retry interval: %s", self.update_interval)
            raise UpdateFailed(f"API error: {exception}") from exception

        except Exception as exception:
            # Catch-all for unexpected errors (e.g., timeout, network issues)
            self.update_interval = self._retry_interval
            LOGGER.debug("Unexpected error during update, switching to retry interval: %s", self.update_interval)
            raise UpdateFailed(f"Unexpected error: {exception}") from exception
