"""
Custom integration to integrate OnlyCat with Home Assistant.

For more details about this integration, please refer to
https://github.com/OnlyCatAI/onlycat-home-assistant
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import slugify

from .api import (
    OnlyCatApiClient,
    OnlyCatApiClientAuthenticationError,
    OnlyCatApiClientCommunicationError,
)
from .const import CONF_VIDEO_STORAGE_MB
from .coordinator import OnlyCatDataUpdateCoordinator
from .data.__init__ import OnlyCatConfigEntry, OnlyCatData
from .data.device import Device
from .data.event_store import EventStore, event_archive
from .frontend import async_register_cards
from .media_source import async_register_video_view
from .outdoor import async_register_outdoor
from .services import async_setup_services
from .video_store import (
    CLEANUP_INTERVAL,
    DEFAULT_LIMIT_MB,
    VideoStore,
    async_remove_video_index,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.DEVICE_TRACKER,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.IMAGE,
]
_LOGGER = logging.getLogger(__name__)
TRACKER_RENAME_VERSION = 4


# https://developers.home-assistant.io/docs/config_entries_index/#setting-up-an-entry
async def async_setup_entry(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
) -> bool:
    """Set up this integration using UI."""
    client = OnlyCatApiClient(
        api_key=entry.data["api_key"], session=async_get_clientsession(hass)
    )
    entry.runtime_data = OnlyCatData(
        client=client,
        devices=[],
        pets=[],
        event_store=EventStore(
            api_client=client, archive=event_archive(hass, entry.entry_id)
        ),
        video_store=VideoStore(
            hass,
            entry.entry_id,
            entry.data["settings"].get(CONF_VIDEO_STORAGE_MB, DEFAULT_LIMIT_MB),
        ),
        settings=entry.data["settings"],
        coordinator=OnlyCatDataUpdateCoordinator(hass=hass, config_entry=entry),
    )
    await entry.runtime_data.event_store.async_restore()
    await entry.runtime_data.video_store.async_restore()
    entry.runtime_data.client.add_event_listener(
        "deviceEventUpdate", entry.runtime_data.event_store.on_device_event_update
    )
    entry.runtime_data.client.add_event_listener(
        "eventUpdate", entry.runtime_data.event_store.on_event_update
    )
    entry.runtime_data.client.add_event_listener(
        "getEvent", entry.runtime_data.event_store.on_get_event
    )
    entry.runtime_data.client.add_event_listener(
        "getEventSummary", entry.runtime_data.event_store.on_get_event_summary
    )
    entry.runtime_data.client.add_event_listener(
        "eventSummaryUpdate", entry.runtime_data.event_store.on_event_summary_update
    )
    entry.runtime_data.client.add_event_listener(
        "rfidLastSeenUpdate", entry.runtime_data.event_store.on_rfid_last_seen_update
    )

    async def refresh_subscriptions(args: dict | None = None) -> None:
        _LOGGER.debug("Refreshing subscriptions, caused by event: %s", args)
        # Events may have been missed until the subscriptions are renewed
        entry.runtime_data.event_store.mark_histories_stale()
        for device in entry.runtime_data.devices:
            await entry.runtime_data.client.send_message(
                "getDevice", {"deviceId": device.device_id, "subscribe": True}
            )
            events = await entry.runtime_data.client.send_message(
                "getDeviceEvents", {"deviceId": device.device_id, "subscribe": True}
            )
            await entry.runtime_data.client.send_message(
                "getRfidLastSeenByDevice",
                {"deviceId": device.device_id, "subscribe": True},
            )
            if events:
                events.sort(
                    key=lambda e: datetime.fromisoformat(
                        e.get(
                            "timestamp",
                            None,
                        )
                        or datetime.min.replace(tzinfo=UTC).isoformat()
                    ),
                    reverse=True,
                )
            if events and "eventId" in events[0]:
                event_id = events[0]["eventId"]
                reply = await entry.runtime_data.event_store.send_get_event_message(
                    device.device_id, event_id, subscribe=False
                )
                access_token = _access_token_from_reply(reply)
                if access_token:
                    await entry.runtime_data.event_store.send_get_event_summary(
                        device.device_id,
                        event_id,
                        access_token,
                        subscribe=False,
                    )
        entry.runtime_data.event_store.mark_histories_stale()

    try:
        await _async_connect_and_load(entry, refresh_subscriptions)
    except BaseException:
        await client.disconnect()
        raise
    entry.runtime_data.client.add_event_listener("connect", refresh_subscriptions)
    entry.runtime_data.client.add_event_listener("userUpdate", refresh_subscriptions)
    await async_setup_services(hass, entry)
    async_register_video_view(hass)
    async_register_outdoor(hass)
    await async_register_cards(hass)
    _remove_camera_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    for device in entry.runtime_data.devices:
        await entry.runtime_data.event_store.run_event_listeners(device.device_id)
        await entry.runtime_data.event_store.run_summary_listeners(device.device_id)
    for pet in entry.runtime_data.event_store.get_pets():
        await entry.runtime_data.event_store.run_pet_listeners(pet.rfid_code)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    async def clean_up_videos(_: datetime) -> None:
        await entry.runtime_data.video_store.async_cleanup(
            entry.runtime_data.event_store.async_starred
        )

    entry.async_on_unload(
        async_track_time_interval(hass, clean_up_videos, CLEANUP_INTERVAL)
    )
    return True


def _access_token_from_reply(reply: object) -> str | None:
    """Return the event access token from a getEvent reply, if present."""
    if not isinstance(reply, dict):
        return None
    body = reply.get("body")
    if isinstance(body, dict) and body.get("accessToken"):
        return body["accessToken"]
    return reply.get("accessToken")


async def _async_connect_and_load(
    entry: OnlyCatConfigEntry,
    refresh_subscriptions: Callable[[dict | None], Awaitable[None]],
) -> None:
    """Connect to the API and load the initial state, mapping API errors."""
    try:
        await entry.runtime_data.client.connect()
        await _initialize_devices(entry)
        await _initialize_pets(entry)
        await entry.runtime_data.coordinator.async_config_entry_first_refresh()
        await refresh_subscriptions(None)
    except OnlyCatApiClientAuthenticationError as err:
        msg = "Invalid OnlyCat API key"
        raise ConfigEntryAuthFailed(msg) from err
    except OnlyCatApiClientCommunicationError as err:
        msg = f"Unable to connect to OnlyCat gateway: {err}"
        raise ConfigEntryNotReady(msg) from err


async def _initialize_devices(entry: OnlyCatConfigEntry) -> None:
    devices = await entry.runtime_data.client.get_devices(subscribe=True)
    for device_id in (device["deviceId"] for device in devices):
        device = Device.from_api_response(
            await entry.runtime_data.client.send_message(
                "getDevice", {"deviceId": device_id, "subscribe": True}
            ),
            entry,
        )
        entry.runtime_data.devices.append(device)

    for device in entry.runtime_data.devices:
        device.settings = entry.runtime_data.settings
        entry.runtime_data.client.add_event_listener(
            "deviceUpdate", device.handle_device_update
        )
        entry.runtime_data.client.add_event_listener(
            "getDevice", device.update_device_from_api
        )
        entry.runtime_data.client.add_event_listener(
            "getDeviceTransitPolicy", device.update_device_transit_policy_from_api
        )
        if device.device_transit_policy_id is not None:
            await entry.runtime_data.client.send_message(
                "getDeviceTransitPolicy",
                {"deviceTransitPolicyId": device.device_transit_policy_id},
            )


async def _initialize_pets(entry: OnlyCatConfigEntry) -> None:
    for device in entry.runtime_data.devices:
        rfids = await entry.runtime_data.client.send_message(
            "getLastSeenRfidCodesByDevice", {"deviceId": device.device_id}
        )
        last_seens = await entry.runtime_data.client.send_message(
            "getRfidLastSeenByDevice", {"deviceId": device.device_id}
        )
        last_seen_rfids = {last_seen["rfidCode"]: last_seen for last_seen in last_seens}
        for rfid in rfids:
            rfid_code = rfid["rfidCode"]
            rfid_profile = await entry.runtime_data.client.send_message(
                "getRfidProfile", {"deviceId": device.device_id, "rfidCode": rfid_code}
            )
            label = rfid_profile.get("label", rfid_code)
            pet = entry.runtime_data.event_store.get_pet_by_rfid(rfid_code)
            pet.label = label
            pet.device_ids.add(device.device_id)
            if rfid_code in last_seen_rfids:
                pet.update_from_last_seen(last_seen_rfids[rfid_code])


async def async_unload_entry(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
) -> bool:
    """Handle removal of an entry."""
    await entry.runtime_data.client.disconnect()
    entry.runtime_data.client.clear_event_listeners()
    await entry.runtime_data.event_store.async_save()
    await entry.runtime_data.video_store.async_save()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
) -> None:
    """Delete the stored events of an entry. The videos stay in the media folder."""
    await event_archive(hass, entry.entry_id).async_remove()
    await async_remove_video_index(hass, entry.entry_id)


async def async_reload_entry(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
) -> None:
    """Reload config entry."""
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_camera_entities(hass: HomeAssistant, entry: OnlyCatConfigEntry) -> None:
    """
    Remove the "Last activity video" cameras of earlier versions.

    The event videos are in the OnlyCat media source now, and the latest still
    is the "Last activity image" entity.
    """
    entity_registry = er.async_get(hass)
    for registry_entry in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        if registry_entry.domain == "camera":
            entity_registry.async_remove(registry_entry.entity_id)


def _tracker_entity_id_update(
    entity_registry: er.EntityRegistry, entry: er.RegistryEntry
) -> dict[str, str] | None:
    """Return the update renaming a default tracker to onlycat_<rfid>."""
    if entry.domain != "device_tracker" or not entry.unique_id.endswith("_tracker"):
        return None
    if entry.entity_id != f"device_tracker.{slugify(entry.unique_id)}":
        return None
    rfid_code = entry.unique_id.removesuffix("_tracker")
    new_entity_id = f"device_tracker.onlycat_{slugify(rfid_code)}"
    if entity_registry.async_is_registered(new_entity_id):
        return None
    return {"new_entity_id": new_entity_id}


async def async_migrate_entry(
    hass: HomeAssistant, config_entry: OnlyCatConfigEntry
) -> bool:
    """Migrate old entry."""
    _LOGGER.info(
        "Migrating configuration from version %s.%s",
        config_entry.version,
        config_entry.minor_version,
    )
    new_data = {**config_entry.data}
    if config_entry.version == 1 and "settings" not in config_entry.data:
        default_settings = {
            "ignore_flap_motion_rules": False,
            "ignore_motion_sensor_rules": False,
            "poll_interval_hours": 1,
        }
        new_data["settings"] = default_settings
    if "api_key" not in config_entry.data and "token" in config_entry.data:
        new_data["api_key"] = new_data.pop("token")
    if config_entry.version < TRACKER_RENAME_VERSION:
        entity_registry = er.async_get(hass)
        await er.async_migrate_entries(
            hass,
            config_entry.entry_id,
            lambda entry: _tracker_entity_id_update(entity_registry, entry),
        )
    hass.config_entries.async_update_entry(
        config_entry, data=new_data, minor_version=1, version=4
    )
    return True
