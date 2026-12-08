"""Config flow for Superior Propane integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from slugify import slugify

from .api import (
    SuperiorPropaneApiClient,
    SuperiorPropaneApiClientAuthenticationError,
    SuperiorPropaneApiClientCommunicationError,
    SuperiorPropaneApiClientError,
)
from .const import (
    CONF_ADAPTIVE_POLLING,
    CONF_ADAPTIVE_THRESHOLDS,
    CONF_INCLUDE_UNMONITORED,
    CONF_MAX_THRESHOLD,
    CONF_MIN_THRESHOLD,
    CONF_UPDATE_INTERVAL,
    DEFAULT_MAX_CONSUMPTION_LITERS,
    DEFAULT_MIN_CONSUMPTION_LITERS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    LOGGER,
)


class SuperiorPropaneFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for Superior Propane."""

    VERSION = 1

    def _get_common_schema(self, defaults: dict | None = None) -> vol.Schema:
        """Return common schema for user and reauth steps."""
        defaults = defaults or {}
        return vol.Schema(
            {
                vol.Required(
                    CONF_USERNAME,
                    default=defaults.get(CONF_USERNAME, vol.UNDEFINED),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
                ),
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )

    async def async_step_user(self, user_input: dict | None = None) -> config_entries.ConfigFlowResult:
        """Handle a flow initialized by the user."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate_credentials(user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
            if not errors:
                await self.async_set_unique_id(slugify(user_input[CONF_USERNAME]))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Superior Propane ({user_input[CONF_USERNAME]})",
                    data={
                        **user_input,
                        CONF_UPDATE_INTERVAL: user_input.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
                        CONF_ADAPTIVE_POLLING: user_input.get(CONF_ADAPTIVE_POLLING, True),
                        CONF_INCLUDE_UNMONITORED: user_input.get(CONF_INCLUDE_UNMONITORED, False),
                        CONF_ADAPTIVE_THRESHOLDS: user_input.get(CONF_ADAPTIVE_THRESHOLDS, True),
                        CONF_MIN_THRESHOLD: user_input.get(CONF_MIN_THRESHOLD, DEFAULT_MIN_CONSUMPTION_LITERS),
                        CONF_MAX_THRESHOLD: user_input.get(CONF_MAX_THRESHOLD, DEFAULT_MAX_CONSUMPTION_LITERS),
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self._get_common_schema().extend(
                {
                    vol.Optional(
                        CONF_UPDATE_INTERVAL,
                        default=DEFAULT_UPDATE_INTERVAL,
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=300,
                            max=86400,
                            step=300,
                            unit_of_measurement="seconds",
                            mode=selector.NumberSelectorMode.BOX,
                        ),
                    ),
                    vol.Optional(
                        CONF_ADAPTIVE_POLLING,
                        default=True,
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_INCLUDE_UNMONITORED,
                        default=False,
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_ADAPTIVE_THRESHOLDS,
                        default=True,
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_MIN_THRESHOLD,
                        default=DEFAULT_MIN_CONSUMPTION_LITERS,
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.01,
                            max=5.0,
                            step=0.01,
                            unit_of_measurement="liters",
                            mode=selector.NumberSelectorMode.BOX,
                        ),
                    ),
                    vol.Optional(
                        CONF_MAX_THRESHOLD,
                        default=DEFAULT_MAX_CONSUMPTION_LITERS,
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=1.0,
                            max=100.0,
                            step=1.0,
                            unit_of_measurement="liters",
                            mode=selector.NumberSelectorMode.BOX,
                        ),
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> config_entries.ConfigFlowResult:
        """Start re-authentication when the stored credentials are rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict | None = None) -> config_entries.ConfigFlowResult:
        """Ask for new credentials and update the existing entry."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()

        if user_input is not None:
            errors = await self._async_validate_credentials(user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
            if not errors:
                # The entry's unique_id is the account email: refuse switching to another account
                await self.async_set_unique_id(slugify(user_input[CONF_USERNAME]))
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                self._get_common_schema(),
                {CONF_USERNAME: reauth_entry.data.get(CONF_USERNAME)},
            ),
            errors=errors,
        )

    async def _async_validate_credentials(self, username: str, password: str) -> dict[str, str]:
        """Log in with a dedicated session and return form errors (empty if valid)."""
        client = SuperiorPropaneApiClient(
            username=username,
            password=password,
            session_factory=lambda: async_create_clientsession(self.hass, auto_cleanup=False),
            # Fail fast: the default polling retries could keep the form spinning for minutes
            max_retries=2,
            retry_delay=0,
        )
        try:
            if not await client.async_test_connection():
                return {"base": "no_tanks"}
        except SuperiorPropaneApiClientAuthenticationError:
            return {"base": "auth"}
        except (SuperiorPropaneApiClientCommunicationError, aiohttp.ClientError, asyncio.TimeoutError):
            return {"base": "connection"}
        except SuperiorPropaneApiClientError as err:
            LOGGER.warning("Superior Propane API error during validation: %s", err)
            return {"base": "unknown"}
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error during credential validation")
            return {"base": "unknown"}
        finally:
            await client.async_close()
        return {}

    @staticmethod
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return SuperiorPropaneOptionsFlowHandler()


class SuperiorPropaneOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for Superior Propane."""

    def __init__(self) -> None:
        """Initialize options flow."""
        self.config_entry: config_entries.ConfigEntry

    async def async_step_init(self, user_input: dict | None = None) -> config_entries.ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            min_threshold = user_input.get(CONF_MIN_THRESHOLD)
            max_threshold = user_input.get(CONF_MAX_THRESHOLD)
            if min_threshold is not None and max_threshold is not None and min_threshold >= max_threshold:
                return self.async_show_form(
                    step_id="init",
                    data_schema=self._get_options_schema(),
                    errors={"base": "invalid_thresholds"},
                )

            data = dict(self.config_entry.data)
            data.update(user_input)
            self.hass.config_entries.async_update_entry(self.config_entry, data=data)
            # Single reload, scheduled after the flow finishes (no update listener)
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            return self.async_create_entry(title="", data={})

        return self.async_show_form(step_id="init", data_schema=self._get_options_schema())

    def _get_options_schema(self) -> vol.Schema:
        """Get the options schema with current values."""
        return vol.Schema(
            {
                vol.Optional(
                    CONF_UPDATE_INTERVAL,
                    default=self.config_entry.data.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=300,
                        max=86400,
                        step=300,
                        unit_of_measurement="seconds",
                        mode=selector.NumberSelectorMode.BOX,
                    ),
                ),
                vol.Optional(
                    CONF_ADAPTIVE_POLLING,
                    default=self.config_entry.data.get(CONF_ADAPTIVE_POLLING, True),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INCLUDE_UNMONITORED,
                    default=self.config_entry.data.get(CONF_INCLUDE_UNMONITORED, False),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_ADAPTIVE_THRESHOLDS,
                    default=self.config_entry.data.get(CONF_ADAPTIVE_THRESHOLDS, True),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_MIN_THRESHOLD,
                    default=self.config_entry.data.get(CONF_MIN_THRESHOLD, DEFAULT_MIN_CONSUMPTION_LITERS),
                    description={"suffix": "Only used when adaptive thresholds are disabled"},
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0.01,
                        max=5.0,
                        step=0.01,
                        unit_of_measurement="liters",
                        mode=selector.NumberSelectorMode.BOX,
                    ),
                ),
                vol.Optional(
                    CONF_MAX_THRESHOLD,
                    default=self.config_entry.data.get(CONF_MAX_THRESHOLD, DEFAULT_MAX_CONSUMPTION_LITERS),
                    description={"suffix": "Only used when adaptive thresholds are disabled"},
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1.0,
                        max=100.0,
                        step=1.0,
                        unit_of_measurement="liters",
                        mode=selector.NumberSelectorMode.BOX,
                    ),
                ),
            }
        )
