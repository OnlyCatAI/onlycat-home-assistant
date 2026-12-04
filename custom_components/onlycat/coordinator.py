"""Coordinator for OnlyCat integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data.__init__ import OnlyCatConfigEntry
    from .data.device import Device
import logging
import math
from datetime import timedelta

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import OnlyCatApiClientCommunicationError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class OnlyCatDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching polling OnlyCat sensor data."""

    def __init__(self, hass: HomeAssistant, config_entry: OnlyCatConfigEntry) -> None:
        """Initialize global OnlyCat data updater."""
        interval = timedelta(
            hours=config_entry.data["settings"].get("poll_interval_hours", 1)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=interval,
        )

    async def fetch_device_transit_policies(self, device: Device) -> None:
        """Fetch transit policies for a device and update the device object."""
        if not self.config_entry.runtime_data.client:
            return
        transit_policies = await self.config_entry.runtime_data.client.send_message(
            "getDeviceTransitPolicies", {"deviceId": device.device_id}
        )
        if transit_policies is None:
            return
        for policy in transit_policies:
            await self.config_entry.runtime_data.client.send_message(
                "getDeviceTransitPolicy",
                {"deviceTransitPolicyId": policy["deviceTransitPolicyId"]},
            )

    async def fetch_pet_locations(self, device: Device) -> None:
        """
        Fetch the last seen location of every pet for a device.

        The OnlyCat app applies manual location corrections server side; those
        are only exposed through ``getRfidLastSeenByDevice``, never pushed, so
        they need to be polled.
        """
        runtime_data = self.config_entry.runtime_data
        if not runtime_data.client:
            return
        last_seens = await runtime_data.client.send_message(
            "getRfidLastSeenByDevice", {"deviceId": device.device_id}
        )
        if not last_seens:
            return
        changed = set()
        for last_seen in last_seens:
            rfid_code = last_seen.get("rfidCode")
            if not rfid_code:
                continue
            pet = runtime_data.event_store.get_pet_by_rfid(rfid_code)
            pet.device_ids.add(device.device_id)
            pet.update_from_last_seen(last_seen)
            changed.add(rfid_code)
        for rfid_code in changed:
            await runtime_data.event_store.run_pet_listeners(rfid_code)

    async def _async_update_data(self) -> dict:
        """Fetch data."""
        _LOGGER.debug("Updating OnlyCat coordinator data")
        data = {}
        for device in self.config_entry.runtime_data.devices:
            try:
                await self.fetch_pet_locations(device)
            except OnlyCatApiClientCommunicationError:
                _LOGGER.exception("Error fetching OnlyCat pet locations")
            await self.fetch_device_transit_policies(device)
            data[device.device_id] = {}
            try:
                data[device.device_id][
                    "errors"
                ] = await self.config_entry.runtime_data.client.send_message(
                    "getDeviceRebootLogs",
                    {
                        "deviceId": device.device_id,
                        "limit": 100,
                        "hours": math.ceil(
                            self.config_entry.data["settings"].get(
                                "poll_interval_hours", 1
                            )
                        ),
                    },
                )
            except OnlyCatApiClientCommunicationError:
                _LOGGER.exception("Error fetching OnlyCat errors")
            if self.config_entry.data["settings"].get("enable_detailed_metrics", False):
                try:
                    data[device.device_id][
                        "metrics"
                    ] = await self.config_entry.runtime_data.client.send_message(
                        "getDeviceTelemetry",
                        {
                            "deviceId": device.device_id,
                            "limit": 1,
                        },
                    )
                except OnlyCatApiClientCommunicationError:
                    _LOGGER.exception("Error fetching OnlyCat metrics")
        return data
