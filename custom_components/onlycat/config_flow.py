"""Adds config flow for OnlyCat."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import (
    OnlyCatApiClient,
    OnlyCatApiClientAuthenticationError,
    OnlyCatApiClientCommunicationError,
    OnlyCatApiClientError,
)
from .const import (
    CONF_ENABLE_DETAILED_METRICS,
    CONF_IGNORE_FLAP_MOTION_RULES,
    CONF_IGNORE_MOTION_SENSOR_RULES,
    CONF_POLL_INTERVAL_HOURS,
    CONF_VIDEO_STORAGE_MB,
    DOMAIN,
    LOGGER,
)
from .video_store import DEFAULT_LIMIT_MB

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)

VIDEO_STORAGE_SELECTOR = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=0,
        max=100_000,
        step=1,
        mode=selector.NumberSelectorMode.BOX,
        unit_of_measurement="MB",
    )
)


class OnlyCatFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for OnlyCat."""

    VERSION = 4

    async def async_step_user(
        self,
        user_input: dict | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Handle a flow initialized by the user."""
        _errors = {}
        if user_input is not None:
            user_id, _errors = await self._async_validate_api_key(
                user_input[CONF_ACCESS_TOKEN]
            )
            if not _errors:
                settings = {
                    "ignore_flap_motion_rules": user_input[
                        CONF_IGNORE_FLAP_MOTION_RULES
                    ],
                    "ignore_motion_sensor_rules": user_input[
                        CONF_IGNORE_MOTION_SENSOR_RULES
                    ],
                    "poll_interval_hours": user_input[CONF_POLL_INTERVAL_HOURS],
                    "video_storage_mb": user_input[CONF_VIDEO_STORAGE_MB],
                    "enable_detailed_metrics": user_input.get(
                        CONF_ENABLE_DETAILED_METRICS, False
                    ),
                }
                _LOGGER.debug("Creating entry with id %s", user_id)
                await self.async_set_unique_id(unique_id=user_id)
                self._abort_if_unique_id_configured()
                return_data = {
                    "user_id": user_id,
                    "api_key": user_input[CONF_ACCESS_TOKEN],
                    "settings": settings,
                }
                return self.async_create_entry(
                    title=user_id,
                    data=return_data,
                )

        stored_limit = (user_input or {}).get(CONF_VIDEO_STORAGE_MB, DEFAULT_LIMIT_MB)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ACCESS_TOKEN,
                        default=(user_input or {}).get(
                            CONF_ACCESS_TOKEN, vol.UNDEFINED
                        ),
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD,
                        ),
                    ),
                    vol.Required(
                        CONF_IGNORE_FLAP_MOTION_RULES,
                        default=(user_input or {}).get(
                            CONF_IGNORE_FLAP_MOTION_RULES, False
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_IGNORE_MOTION_SENSOR_RULES,
                        default=(user_input or {}).get(
                            CONF_IGNORE_MOTION_SENSOR_RULES, False
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_POLL_INTERVAL_HOURS,
                        default=(user_input or {}).get(CONF_POLL_INTERVAL_HOURS, 1),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.25,
                            max=24,
                            step=0.25,
                        )
                    ),
                    vol.Required(
                        CONF_VIDEO_STORAGE_MB, default=stored_limit
                    ): VIDEO_STORAGE_SELECTOR,
                    vol.Optional(
                        CONF_ENABLE_DETAILED_METRICS,
                        default=(user_input or {}).get(
                            CONF_ENABLE_DETAILED_METRICS, False
                        ),
                    ): selector.BooleanSelector(),
                },
            ),
            errors=_errors,
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002 (required by HA signature)
    ) -> config_entries.ConfigFlowResult:
        """Handle reauthentication when the stored API key is rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for a new API key and validate it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_id, errors = await self._async_validate_api_key(
                user_input[CONF_ACCESS_TOKEN]
            )
            if not errors:
                if user_id is not None:
                    await self.async_set_unique_id(user_id)
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(),
                    data_updates={"api_key": user_input[CONF_ACCESS_TOKEN]},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCESS_TOKEN): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD,
                        ),
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle a reconfiguration flow."""
        errors: dict[str, str] = {}
        config_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        settings = {
            "ignore_flap_motion_rules": False,
            "ignore_motion_sensor_rules": False,
            "poll_interval_hours": 1,
            "enable_detailed_metrics": False,
        }
        if user_input is not None and config_entry is not None:
            settings["ignore_flap_motion_rules"] = user_input[
                CONF_IGNORE_FLAP_MOTION_RULES
            ]
            settings["ignore_motion_sensor_rules"] = user_input[
                CONF_IGNORE_MOTION_SENSOR_RULES
            ]
            settings["poll_interval_hours"] = user_input[CONF_POLL_INTERVAL_HOURS]
            settings["video_storage_mb"] = user_input[CONF_VIDEO_STORAGE_MB]
            settings["enable_detailed_metrics"] = user_input.get(
                CONF_ENABLE_DETAILED_METRICS, False
            )
            return self.async_update_reload_and_abort(
                config_entry,
                unique_id=config_entry.unique_id,
                data={
                    "user_id": config_entry.data["user_id"],
                    "api_key": config_entry.data["api_key"],
                    "settings": settings,
                },
            )
        stored_limit = (config_entry.data["settings"] if config_entry else {}).get(
            CONF_VIDEO_STORAGE_MB, DEFAULT_LIMIT_MB
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_IGNORE_FLAP_MOTION_RULES,
                        default=(user_input or {}).get(
                            CONF_IGNORE_FLAP_MOTION_RULES, False
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_IGNORE_MOTION_SENSOR_RULES,
                        default=(user_input or {}).get(
                            CONF_IGNORE_MOTION_SENSOR_RULES, False
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_POLL_INTERVAL_HOURS,
                        default=(user_input or {}).get(CONF_POLL_INTERVAL_HOURS, 6),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.25,
                            max=24,
                            step=0.25,
                        )
                    ),
                    vol.Required(
                        CONF_VIDEO_STORAGE_MB, default=stored_limit
                    ): VIDEO_STORAGE_SELECTOR,
                    vol.Optional(
                        CONF_ENABLE_DETAILED_METRICS,
                        default=(user_input or {}).get(
                            CONF_ENABLE_DETAILED_METRICS, False
                        ),
                    ): selector.BooleanSelector(),
                },
            ),
            errors=errors,
        )

    async def _async_validate_api_key(
        self, api_key: str
    ) -> tuple[str | None, dict[str, str]]:
        """Validate an API key, return the account's user id and form errors."""
        _LOGGER.debug("Initializing API client")
        client = OnlyCatApiClient(
            api_key,
            session=async_create_clientsession(self.hass),
        )
        user_id: str | None = None

        async def on_user_update(data: Any) -> None:
            nonlocal user_id
            if data is not None and "id" in data:
                user_id = str(data["id"])

        client.add_event_listener("userUpdate", on_user_update)
        try:
            await self._validate_connection(client)
        except OnlyCatApiClientAuthenticationError as exception:
            LOGGER.warning(exception)
            return None, {"base": "auth"}
        except OnlyCatApiClientCommunicationError as exception:
            LOGGER.error(exception)
            return None, {"base": "connection"}
        except OnlyCatApiClientError as exception:
            LOGGER.exception(exception)
            return None, {"base": "unknown"}
        return user_id, {}

    async def _validate_connection(self, client: OnlyCatApiClient) -> None:
        """Validate connection."""
        try:
            await client.connect()
            await client.get_devices(subscribe=False)
        finally:
            await client.disconnect()
