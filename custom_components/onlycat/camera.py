"""Camera platform for OnlyCat."""

from __future__ import annotations

import io
import logging
import threading
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING

import aiohttp
import av
from homeassistant.components.camera import (
    Camera,
    CameraEntityDescription,
    async_get_still_stream,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

if TYPE_CHECKING:
    from aiohttp import web
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data.__init__ import OnlyCatConfigEntry
    from .data.device import Device
    from .data.event import Event
    from .data.event_store import EventStore

_LOGGER = logging.getLogger(__name__)

VIDEO_BASEURL = "https://gateway.onlycat.com/sharing/video/"
THUMB_BASEURL = "https://gateway.onlycat.com/events/"

VIDEO_TIMEOUT = 120
MAX_VIDEO_BYTES = 64 * 1024 * 1024
DEFAULT_FRAME_RATE = 10.0
JPEG_QUALITY = 80


class _Clip:
    """A downloaded event video that is decoded into JPEG frames one by one."""

    def __init__(self, data: bytes) -> None:
        """Open the video, raises if it has no video stream."""
        # Closing the container while another thread decodes a frame crashes Python
        self._lock = threading.Lock()
        self._container = av.open(io.BytesIO(data))
        stream = self._container.streams.video[0]
        rate = stream.average_rate or DEFAULT_FRAME_RATE
        self.interval = 1 / float(rate)
        self._frames = self._container.decode(stream)

    def next_jpeg(self) -> bytes | None:
        """Return the next frame as JPEG, or None at the end of the video."""
        with self._lock:
            frame = next(self._frames, None)
            if frame is None:
                return None
            buffer = io.BytesIO()
            frame.to_image().save(buffer, "JPEG", quality=JPEG_QUALITY)
            return buffer.getvalue()

    def close(self) -> None:
        """Close the video."""
        with self._lock:
            self._container.close()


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
    """OnlyCat camera class for last activity video."""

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
            frame_to_show = (
                self._current_event.poster_frame_index
                if self._current_event.poster_frame_index is not None
                else self._current_event.frame_count // 2
                if self._current_event.frame_count is not None
                else 1
            )
            url = (
                f"{THUMB_BASEURL}"
                f"{self._current_event.device_id}/"
                f"{self._current_event.event_id}/"
                f"{frame_to_show}"
            )
            session = async_get_clientsession(self.hass)
            async with session.get(url) as resp:
                if resp.status == HTTPStatus.OK:
                    image = await resp.read()
                    self._event_store.set_current_image(
                        self.device.device_id, image, self._current_event.event_id
                    )
        return image

    async def _async_open_clip(self) -> _Clip | None:
        """Download the video of the current event, None if it is not available."""
        event = self._current_event
        # Requests for a running event fail or wait until it has ended
        if not event or not event.access_token or event.frame_count is None:
            return None
        url = (
            f"{VIDEO_BASEURL}{event.device_id}/{event.event_id}?t={event.access_token}"
        )
        data = bytearray()
        try:
            async with async_get_clientsession(self.hass).get(
                url, timeout=aiohttp.ClientTimeout(total=VIDEO_TIMEOUT)
            ) as resp:
                if resp.status != HTTPStatus.OK:
                    _LOGGER.debug(
                        "OnlyCat video for event %s not available (status %s)",
                        event.event_id,
                        resp.status,
                    )
                    return None
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    data += chunk
                    if len(data) > MAX_VIDEO_BYTES:
                        _LOGGER.debug(
                            "OnlyCat video for event %s is too large", event.event_id
                        )
                        return None
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Error downloading OnlyCat video: %s", err)
            return None
        try:
            return await self.hass.async_add_executor_job(_Clip, bytes(data))
        except (av.FFmpegError, IndexError) as err:
            _LOGGER.debug(
                "OnlyCat video for event %s cannot be read: %s", event.event_id, err
            )
            return None

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        """
        Play the video of the last event once, at its own frame rate.

        The video is a finished recording. Home Assistant's HLS stream cannot
        play it: it keeps a few seconds, marks the camera unavailable when the
        source ends and restarts it. Without the stream feature the frontend
        shows this MJPEG stream instead.
        """
        clip = await self._async_open_clip()
        if clip is None:
            return await super().handle_async_mjpeg_stream(request)
        try:
            return await async_get_still_stream(
                request,
                partial(self.hass.async_add_executor_job, clip.next_jpeg),
                self.content_type,
                clip.interval,
            )
        finally:
            await self.hass.async_add_executor_job(clip.close)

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
