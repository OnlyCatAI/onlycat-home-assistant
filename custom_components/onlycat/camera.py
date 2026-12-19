"""Camera platform for OnlyCat."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

from homeassistant.components.camera import Camera, CameraEntityDescription
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data.__init__ import OnlyCatConfigEntry
    from .data.device import Device
    from .data.event import Event
    from .data.event_store import EventStore

_LOGGER = logging.getLogger(__name__)

THUMB_BASEURL = "https://gateway.onlycat.com/events/"

ENTITY_DESCRIPTION = CameraEntityDescription(
    key="OnlyCat",
    name="Last activity video",
    translation_key="onlycat_last_activity_video",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the camera platform."""
    if not hasattr(entry.runtime_data, "camera_entities"):
        entry.runtime_data.camera_entities = {}

    entities: list[OnlyCatLastVideo] = [
        OnlyCatLastVideo(
            hass=hass, device=device, event_store=entry.runtime_data.event_store
        )
        for device in entry.runtime_data.devices
    ]

    async_add_entities(entities)


class OnlyCatLastVideo(Camera):
    """
    OnlyCat camera showing the preview image of the last activity.

    The event video is a finished recording, not a live stream, so it is not
    offered as a stream source: Home Assistant's stream worker treats the end
    of the file as a failure and restarts it in a loop. The videos are
    available through the OnlyCat media source instead.
    """

    _attr_has_entity_name = True

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info to map to a device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.device_id)},
            name=self.device.description,
            serial_number=self.device.device_id,
        )

    def __init__(
        self, hass: HomeAssistant, device: Device, event_store: EventStore
    ) -> None:
        """Initialize the camera entity."""
        super().__init__()
        self.hass = hass
        self.device: Device = device
        self.entity_description = ENTITY_DESCRIPTION
        self._current_event: Event | None = None
        self._attr_unique_id = (
            device.device_id.replace("-", "_").lower() + "_last_activity_video"
        )
        self._event_store = event_store
        self.entity_id = "camera." + self._attr_unique_id
        self._cached_image: bytes | None = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to updates once the entity has been added to hass."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._event_store.add_event_listener(
                self.device.device_id, self.on_event_update
            )
        )

    async def async_camera_image(
        self,
        width: int | None = None,  # noqa: ARG002
        height: int | None = None,  # noqa: ARG002
    ) -> bytes | None:
        """Return a thumbnail image for the camera preview."""
        event_id, image = self._event_store.get_current_image(self.device.device_id)
        if self._current_event is not None and (
            image is None or event_id != self._current_event.event_id
        ):
            url = (
                f"{THUMB_BASEURL}"
                f"{self._current_event.device_id}/"
                f"{self._current_event.event_id}/"
                f"{self._current_event.thumbnail_frame}"
            )
            session = async_get_clientsession(self.hass)
            async with session.get(url) as resp:
                if resp.status == HTTPStatus.OK:
                    image = await resp.read()
                    self._event_store.set_current_image(
                        self.device.device_id, image, self._current_event.event_id
                    )
        return image

    async def on_event_update(self, event: Event) -> None:
        """Handle event update."""
        if (
            self._current_event
            and self._current_event.event_id is not None
            and event.event_id is not None
            and event.event_id < self._current_event.event_id
        ):
            return
        self._current_event = event
        self.async_write_ha_state()
