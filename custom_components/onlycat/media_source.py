"""
Media source for the videos of OnlyCat flap events.

The event videos are finished MP4 recordings. They are offered here as media,
which the frontend plays in a normal video player. Home Assistant's camera
stream cannot play them: it treats the end of the file as a failure.

The browser does not load the videos from the OnlyCat gateway itself: it
loads them through OnlyCatVideoView, so the access tokens of the events stay
in Home Assistant.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Literal

import aiohttp
from aiohttp import hdrs, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import OnlyCatApiClientError
from .const import DOMAIN
from .data.event import Event, EventClassification

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data.__init__ import OnlyCatConfigEntry
    from .data.device import Device

_LOGGER = logging.getLogger(__name__)

VIDEO_BASEURL = "https://gateway.onlycat.com/sharing/video/"
THUMB_BASEURL = "https://gateway.onlycat.com/events/"
VIDEO_MIME_TYPE = "video/mp4"
PROXY_URL = "/api/onlycat/video/{device_id}/{event_id}"

MAX_EVENTS = 50
# Newest events tried for "latest": the newest one may still be recording
LATEST_CANDIDATES = 3
LATEST: Final = "latest"
MAX_CACHED_URLS = 32
CHUNK_SIZE = 64 * 1024
DATA_VIDEO_URLS = f"{DOMAIN}_video_urls"
DATA_VIEW_REGISTERED = f"{DOMAIN}_video_view_registered"

# Headers of the gateway response that the browser needs to play and seek
FORWARDED_HEADERS = (
    hdrs.CONTENT_TYPE,
    hdrs.CONTENT_LENGTH,
    hdrs.CONTENT_RANGE,
    hdrs.ACCEPT_RANGES,
    hdrs.ETAG,
    hdrs.LAST_MODIFIED,
)


class VideoUnavailableError(Exception):
    """The video of an event cannot be played (yet)."""


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Set up the OnlyCat media source."""
    return OnlyCatMediaSource(hass)


def async_register_video_view(hass: HomeAssistant) -> None:
    """Register the video proxy view, once for all config entries."""
    if hass.data.get(DATA_VIEW_REGISTERED):
        return
    hass.http.register_view(OnlyCatVideoView(hass))
    hass.data[DATA_VIEW_REGISTERED] = True


def _find_device(
    hass: HomeAssistant, device_id: str
) -> tuple[OnlyCatConfigEntry, Device] | None:
    """Return the config entry and device of a device ID."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        for device in entry.runtime_data.devices:
            if device.device_id == device_id:
                return entry, device
    return None


def _event_from_reply(reply: object) -> Event | None:
    """Return the event of a getEvent reply."""
    if isinstance(reply, dict) and isinstance(reply.get("body"), dict):
        reply = reply["body"]
    if not isinstance(reply, dict):
        return None
    return Event.from_api_response(reply)


async def async_get_video_url(
    hass: HomeAssistant, device_id: str, event_id: int
) -> str:
    """
    Return the gateway URL of the video of an event, including its token.

    The URLs of finished events are cached, as a browser sends several
    requests for one video while seeking.
    """
    cache: OrderedDict[tuple[str, int], str] = hass.data.setdefault(
        DATA_VIDEO_URLS, OrderedDict()
    )
    key = (device_id, event_id)
    if (url := cache.get(key)) is not None:
        cache.move_to_end(key)
        return url

    if (found := _find_device(hass, device_id)) is None:
        msg = f"Unknown OnlyCat device {device_id}"
        raise VideoUnavailableError(msg)
    entry, _ = found
    try:
        # Without notifying the listeners: they treat the reply as the newest
        # event of the device, which an older event picked here is not
        reply = await entry.runtime_data.client.send_message(
            "getEvent",
            {"deviceId": device_id, "eventId": event_id, "subscribe": False},
            notify_listeners=False,
        )
    except OnlyCatApiClientError as err:
        msg = f"Cannot get OnlyCat event {event_id}: {err}"
        raise VideoUnavailableError(msg) from err

    event = _event_from_reply(reply)
    if event is None or not event.access_token:
        msg = f"OnlyCat event {event_id} has no video"
        raise VideoUnavailableError(msg)
    # The gateway fails or holds the request until a running event has ended
    if event.frame_count is None:
        msg = f"OnlyCat event {event_id} is still being recorded"
        raise VideoUnavailableError(msg)

    url = f"{VIDEO_BASEURL}{device_id}/{event_id}?t={event.access_token}"
    cache[key] = url
    while len(cache) > MAX_CACHED_URLS:
        cache.popitem(last=False)
    return url


def _parse_identifier(
    identifier: str | None,
) -> tuple[str | None, int | Literal["latest"] | None]:
    """Split an identifier into device ID and event ID, or "latest"."""
    if not identifier:
        return None, None
    device_id, _, event_id = identifier.partition("/")
    if not event_id:
        return device_id, None
    if event_id == LATEST:
        return device_id, LATEST
    try:
        return device_id, int(event_id)
    except ValueError as err:
        msg = f"Invalid OnlyCat media ID {identifier}"
        raise Unresolvable(msg) from err


class OnlyCatMediaSource(MediaSource):
    """
    Media source with the event videos of the OnlyCat flaps.

    Identifiers: "" for the list of flaps, "<device_id>" for the events of a
    flap, "<device_id>/<event_id>" for the video of an event and
    "<device_id>/latest" for the video of the newest finished event of a flap.
    """

    name = "OnlyCat"

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the media source."""
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Return the URL of the proxy for the video of an event."""
        device_id, event_id = _parse_identifier(item.identifier)
        if device_id is None or event_id is None:
            msg = f"Not an OnlyCat event video: {item.identifier}"
            raise Unresolvable(msg)
        if event_id == LATEST:
            event_id = await self._async_resolve_latest(device_id)
        else:
            # Fail here rather than in the video player when it cannot play
            try:
                await async_get_video_url(self.hass, device_id, event_id)
            except VideoUnavailableError as err:
                raise Unresolvable(str(err)) from err
        # Home Assistant signs this relative URL for the browser. It names the
        # event, so a new event does not change a video that is playing.
        return PlayMedia(
            PROXY_URL.format(device_id=device_id, event_id=event_id),
            VIDEO_MIME_TYPE,
        )

    async def _async_resolve_latest(self, device_id: str) -> int:
        """Return the ID of the newest event of a flap with a playable video."""
        if (found := _find_device(self.hass, device_id)) is None:
            msg = f"Unknown OnlyCat device {device_id}"
            raise Unresolvable(msg)
        events = await _async_device_events(*found)
        reason = f"OnlyCat device {device_id} has no events"
        for event in events[:LATEST_CANDIDATES]:
            try:
                await async_get_video_url(self.hass, device_id, event.event_id)
            except VideoUnavailableError as err:
                reason = str(err)
                continue
            return event.event_id
        raise Unresolvable(reason)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Return the flaps, or the recent events of a flap."""
        device_id, event_id = _parse_identifier(item.identifier)
        if device_id is None:
            return self._browse_devices()
        if event_id is not None:
            msg = "An OnlyCat video cannot be browsed"
            raise Unresolvable(msg)
        if (found := _find_device(self.hass, device_id)) is None:
            msg = f"Unknown OnlyCat device {device_id}"
            raise Unresolvable(msg)
        return await self._browse_events(*found)

    def _browse_devices(self) -> BrowseMediaSource:
        """Return one folder per flap."""
        children = [
            BrowseMediaSource(
                domain=DOMAIN,
                identifier=device.device_id,
                media_class=MediaClass.DIRECTORY,
                media_content_type=MediaType.VIDEO,
                children_media_class=MediaClass.VIDEO,
                title=device.description or device.device_id,
                can_play=False,
                can_expand=True,
            )
            for entry in self.hass.config_entries.async_loaded_entries(DOMAIN)
            for device in entry.runtime_data.devices
        ]
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=None,
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.VIDEO,
            children_media_class=MediaClass.DIRECTORY,
            title=self.name,
            can_play=False,
            can_expand=True,
            children=children,
        )

    async def _browse_events(
        self, entry: OnlyCatConfigEntry, device: Device
    ) -> BrowseMediaSource:
        """Return the latest video and the most recent events of a flap."""
        events = await _async_device_events(entry, device)
        pet_names = {
            pet.rfid_code: pet.label or pet.rfid_code
            for pet in entry.runtime_data.event_store.get_pets()
        }
        children = [
            BrowseMediaSource(
                domain=DOMAIN,
                identifier=f"{device.device_id}/{event.event_id}",
                media_class=MediaClass.VIDEO,
                media_content_type=VIDEO_MIME_TYPE,
                title=_event_title(event, pet_names),
                can_play=True,
                can_expand=False,
                thumbnail=(
                    f"{THUMB_BASEURL}{device.device_id}/{event.event_id}/"
                    f"{event.thumbnail_frame}"
                ),
            )
            for event in events[:MAX_EVENTS]
        ]
        if events:
            children.insert(
                0,
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"{device.device_id}/{LATEST}",
                    media_class=MediaClass.VIDEO,
                    media_content_type=VIDEO_MIME_TYPE,
                    title="Latest event",
                    can_play=True,
                    can_expand=False,
                    thumbnail=children[0].thumbnail,
                ),
            )
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=device.device_id,
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.VIDEO,
            children_media_class=MediaClass.VIDEO,
            title=device.description or device.device_id,
            can_play=False,
            can_expand=True,
            children=children,
        )


async def _async_device_events(
    entry: OnlyCatConfigEntry, device: Device
) -> list[Event]:
    """Return the recent events of a flap, newest first."""
    try:
        # Without notifying the listeners, like getEvent above
        reply = await entry.runtime_data.client.send_message(
            "getDeviceEvents",
            {"deviceId": device.device_id, "subscribe": False},
            notify_listeners=False,
        )
    except OnlyCatApiClientError as err:
        msg = f"Cannot get the events of {device.device_id}: {err}"
        raise Unresolvable(msg) from err

    events = [
        event
        for raw in reply or []
        if isinstance(raw, dict)
        and (event := Event.from_api_response(raw)) is not None
        and event.event_id is not None
    ]
    events.sort(
        key=lambda event: event.timestamp or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    return events


def _event_title(event: Event, pet_names: dict[str, str]) -> str:
    """Return the title of an event: its local time, pets and classification."""
    parts = [
        dt_util.as_local(event.timestamp).strftime("%Y-%m-%d %H:%M:%S")
        if event.timestamp
        else f"Event {event.event_id}"
    ]
    parts.extend(pet_names.get(rfid, rfid) for rfid in event.rfid_codes or [])
    if event.event_classification not in (None, EventClassification.UNKNOWN):
        parts.append(event.event_classification.name.replace("_", " ").capitalize())
    return " · ".join(parts)


class OnlyCatVideoView(HomeAssistantView):
    """
    Pass the video of an event through from the OnlyCat gateway.

    Range requests are forwarded, so the browser can seek.
    """

    url = PROXY_URL
    name = "api:onlycat:video"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the view."""
        self.hass = hass

    async def get(
        self, request: web.Request, device_id: str, event_id: str
    ) -> web.StreamResponse:
        """Stream the video of an event."""
        try:
            url = await async_get_video_url(self.hass, device_id, int(event_id))
        except ValueError:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        except VideoUnavailableError as err:
            _LOGGER.debug("%s", err)
            return web.Response(status=HTTPStatus.NOT_FOUND, text=str(err))

        headers: dict[str, Any] = {}
        if range_header := request.headers.get(hdrs.RANGE):
            headers[hdrs.RANGE] = range_header

        response: web.StreamResponse | None = None
        try:
            async with async_get_clientsession(self.hass).get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(sock_connect=10, sock_read=60),
            ) as upstream:
                if upstream.status not in (HTTPStatus.OK, HTTPStatus.PARTIAL_CONTENT):
                    # The cached token may have expired, get a new one next time
                    hass_cache = self.hass.data.get(DATA_VIDEO_URLS, {})
                    hass_cache.pop((device_id, int(event_id)), None)
                    _LOGGER.debug(
                        "OnlyCat video for event %s not available (status %s)",
                        event_id,
                        upstream.status,
                    )
                    return web.Response(status=HTTPStatus.BAD_GATEWAY)
                response = web.StreamResponse(
                    status=upstream.status,
                    headers={
                        name: upstream.headers[name]
                        for name in FORWARDED_HEADERS
                        if name in upstream.headers
                    },
                )
                if hdrs.CONTENT_TYPE not in upstream.headers:
                    response.content_type = VIDEO_MIME_TYPE
                await response.prepare(request)
                async for chunk in upstream.content.iter_chunked(CHUNK_SIZE):
                    await response.write(chunk)
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Error loading OnlyCat video of event %s: %s", event_id, err)
            if response is None:
                return web.Response(status=HTTPStatus.BAD_GATEWAY)
        except ConnectionResetError:
            # The browser stopped loading, for example to seek
            pass
        return response
