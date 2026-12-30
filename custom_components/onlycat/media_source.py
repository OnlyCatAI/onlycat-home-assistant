"""
Media source for the videos of OnlyCat flap events.

The event videos are finished MP4 recordings. They are offered here as media,
which the frontend plays in a normal video player. Home Assistant's camera
stream cannot play them: it treats the end of the file as a failure.

The browser does not load the videos from the OnlyCat gateway itself: it
loads them through OnlyCatVideoView, so the access tokens of the events stay
in Home Assistant. A played video is kept in the media folder, see VideoStore.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Literal

import aiohttp
import voluptuous as vol
from aiohttp import hdrs, web
from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.media_player import (
    MediaClass,
    MediaType,
    SearchMedia,
    SearchMediaQuery,
)
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .api import OnlyCatApiClientError
from .const import DOMAIN
from .data.event import Event, EventClassification, EventTriggerSource
from .data.event_summary import SubEventAction

if TYPE_CHECKING:
    from pathlib import Path

    from homeassistant.core import HomeAssistant

    from .data.__init__ import OnlyCatConfigEntry
    from .data.device import Device
    from .data.event_summary import EventSummary

_LOGGER = logging.getLogger(__name__)

VIDEO_BASEURL = "https://gateway.onlycat.com/sharing/video/"
THUMB_BASEURL = "https://gateway.onlycat.com/events/"
VIDEO_MIME_TYPE = "video/mp4"
PROXY_URL = "/api/onlycat/video/{device_id}/{event_id}"

MAX_EVENTS = 50
# Media sources can be searched since Home Assistant 2026.8
SEARCH_SUPPORTED = hasattr(MediaSource, "async_search_media")
MAX_SEARCH_RESULTS = 200
# Older pages of events that one request of the card loads at most, while it
# looks for videos with a rare label
MAX_OLDER_PAGES = 10
# Newest events tried for "latest": the newest one may still be recording
LATEST_CANDIDATES = 3
LATEST: Final = "latest"
MAX_CACHED_URLS = 32
ERR_OFFLINE: Final = "offline"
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


# Labels in the event titles. The media browser searches the titles, so these
# are the words to search for.
LABELS: Final = {
    "clear": "Clear",
    "suspicious": "Suspicious",
    "contraband": "Contraband",
    "human_activity": "Human activity",
    "remote_unlock": "Remote unlock",
    "unknown_animal": "Unknown animal",
    "blocked": "Blocked",
    "starred": "Starred",
}


class VideoUnavailableError(Exception):
    """The video of an event cannot be played (yet)."""


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Set up the OnlyCat media source."""
    return OnlyCatMediaSource(hass)


def async_register_video_view(hass: HomeAssistant) -> None:
    """Register the video proxy and the video list, once for all config entries."""
    if hass.data.get(DATA_VIEW_REGISTERED):
        return
    hass.http.register_view(OnlyCatVideoView(hass))
    websocket_api.async_register_command(hass, websocket_videos)
    hass.data[DATA_VIEW_REGISTERED] = True


def waits_for_server(hass: HomeAssistant) -> bool:
    """Return whether Home Assistant was started while OnlyCat is offline."""
    return any(
        entry.state is ConfigEntryState.SETUP_RETRY
        for entry in hass.config_entries.async_entries(DOMAIN)
    )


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


async def async_get_video(
    hass: HomeAssistant, device_id: str, event_id: int
) -> tuple[str, Event]:
    """
    Return the gateway URL of the video of an event, with its token, and the event.

    The URLs of finished events are cached, as a browser sends several
    requests for one video while seeking.
    """
    cache: OrderedDict[tuple[str, int], tuple[str, Event]] = hass.data.setdefault(
        DATA_VIDEO_URLS, OrderedDict()
    )
    key = (device_id, event_id)
    if (cached := cache.get(key)) is not None:
        cache.move_to_end(key)
        return cached

    if (found := _find_device(hass, device_id)) is None:
        msg = f"Unknown OnlyCat device {device_id}"
        raise VideoUnavailableError(msg)
    entry, _ = found
    try:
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
    if event.frame_count is None:
        msg = f"OnlyCat event {event_id} is still being recorded"
        raise VideoUnavailableError(msg)

    url = f"{VIDEO_BASEURL}{device_id}/{event_id}?t={event.access_token}"
    event.event_id = event_id
    cache[key] = (url, event)
    while len(cache) > MAX_CACHED_URLS:
        cache.popitem(last=False)
    return url, event


async def _async_check_video(
    hass: HomeAssistant, device_id: str, event_id: int
) -> None:
    """Raise VideoUnavailableError if the video of an event cannot be played."""
    if (found := _find_device(hass, device_id)) is not None:
        entry, _ = found
        if await entry.runtime_data.video_store.async_get(device_id, event_id):
            return
    await async_get_video(hass, device_id, event_id)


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
            try:
                await _async_check_video(self.hass, device_id, event_id)
            except VideoUnavailableError as err:
                raise Unresolvable(str(err)) from err
        return PlayMedia(
            PROXY_URL.format(device_id=device_id, event_id=event_id),
            VIDEO_MIME_TYPE,
        )

    async def _async_resolve_latest(self, device_id: str) -> int:
        """Return the ID of the newest event of a flap with a playable video."""
        if (found := _find_device(self.hass, device_id)) is None:
            msg = f"Unknown OnlyCat device {device_id}"
            raise Unresolvable(msg)
        events = await _async_recent_events(*found)
        reason = f"OnlyCat device {device_id} has no events"
        for event in events[:LATEST_CANDIDATES]:
            try:
                await _async_check_video(self.hass, device_id, event.event_id)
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
        events = (await _async_recent_events(entry, device))[:MAX_EVENTS]
        titles = await _async_titles(self.hass, entry, device)
        await titles.async_load_summaries(events)
        children = [
            _event_media(device, event, titles.title(event)) for event in events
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
            can_search=SEARCH_SUPPORTED,
            children=children,
        )

    async def async_search_media(
        self, item: MediaSourceItem, query: SearchMediaQuery
    ) -> SearchMedia:
        """
        Search the titles of the known events of a flap, newest first.

        Every word of the query has to be in the title.
        """
        device_id, event_id = _parse_identifier(item.identifier)
        if event_id is not None or device_id is None:
            msg = "Only the events of an OnlyCat flap can be searched"
            raise Unresolvable(msg)
        if (found := _find_device(self.hass, device_id)) is None:
            msg = f"Unknown OnlyCat device {device_id}"
            raise Unresolvable(msg)
        words = query.search_query.casefold().split()
        classes = query.media_filter_classes
        if not words or (classes and MediaClass.VIDEO not in classes):
            return SearchMedia(result=[])

        titles, matches = await _async_find_events(self.hass, *found, words=words)
        matches = matches[:MAX_SEARCH_RESULTS]
        await titles.async_load_summaries(matches)
        return SearchMedia(
            result=[
                _event_media(found[1], event, titles.title(event)) for event in matches
            ]
        )


async def _async_find_events(
    hass: HomeAssistant,
    entry: OnlyCatConfigEntry,
    device: Device,
    *,
    label: str | None = None,
    words: list[str] | None = None,
) -> tuple[_Titles, list[Event]]:
    """Return the events with a label or with all words in the title, newest first."""
    try:
        events = await entry.runtime_data.event_store.get_history(
            device.device_id
        ).async_events()
    except OnlyCatApiClientError as err:
        msg = f"Cannot get the events of {device.device_id}: {err}"
        raise Unresolvable(msg) from err
    titles = await _async_titles(hass, entry, device)
    if label == "starred" or words:
        events = entry.runtime_data.event_store.get_history(
            device.device_id
        ).with_starred(events)
    if label == "blocked" or any(
        word in titles.labels["blocked"].casefold() for word in words or []
    ):
        # Loading the summaries of all events would take too long: look for
        # blocked visits among those that are likely to be blocked, and among
        # those that were looked up before
        await titles.async_load_summaries(
            [
                event
                for index, event in enumerate(events)
                if index < MAX_EVENTS
                or titles.is_unknown_animal(event)
                or event.effective_classification == EventClassification.CONTRABAND
            ]
        )
        history = entry.runtime_data.event_store.get_history(device.device_id)
        titles.summaries |= history.known_summaries(events)
    if label:
        events = [event for event in events if label in titles.event_labels(event)]
    if words:
        events = [
            event
            for event in events
            if all(word in titles.title(event).casefold() for word in words)
        ]
    return titles, events


@websocket_api.websocket_command(
    {
        vol.Required("type"): "onlycat/videos",
        vol.Optional("device_id"): str,
        vol.Optional("label"): vol.In(LABELS),
        vol.Optional("after_event_id"): int,
        vol.Optional("load_older", default=False): bool,
        vol.Optional("limit", default=30): vol.All(int, vol.Range(min=1, max=100)),
    }
)
@websocket_api.async_response
async def websocket_videos(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """
    Return a page of the event videos of a flap, newest first.

    The media browser has no pages. A page starts after the event with the ID
    after_event_id. Without a device ID the first flap is used. With load_older,
    older events are requested from OnlyCat if the known ones do not fill the page.
    """
    device_id = msg.get("device_id")
    found = (
        _find_device(hass, device_id)
        if device_id
        else next(
            (
                (entry, device)
                for entry in hass.config_entries.async_loaded_entries(DOMAIN)
                for device in entry.runtime_data.devices
            ),
            None,
        )
    )
    if found is None:
        connection.send_error(
            msg["id"],
            ERR_OFFLINE if waits_for_server(hass) else websocket_api.ERR_NOT_FOUND,
            "OnlyCat flap not found",
        )
        return
    entry, device = found
    label = msg.get("label")
    history = entry.runtime_data.event_store.get_history(device.device_id)
    try:
        titles, events = await _async_find_events(hass, entry, device, label=label)
        start = _page_start(events, msg.get("after_event_id"))
        # All starred events are known already
        can_load_older = label != "starred"
        for _ in range(MAX_OLDER_PAGES if msg.get("load_older") else 0):
            if (
                start + msg["limit"] <= len(events)
                or not can_load_older
                or not history.has_older
            ):
                break
            await history.async_load_older()
            titles, events = await _async_find_events(hass, entry, device, label=label)
            start = _page_start(events, msg.get("after_event_id"))
    except (OnlyCatApiClientError, Unresolvable) as err:
        connection.send_error(msg["id"], ERR_OFFLINE, str(err))
        return
    has_older = can_load_older and history.has_older
    page = events[start : start + msg["limit"]]
    await titles.async_load_summaries(page)
    connection.send_result(
        msg["id"],
        {
            "device_id": device.device_id,
            "total": len(events),
            # There can be more than the total, among the older events
            "has_older": has_older,
            "has_more": has_older or start + len(page) < len(events),
            "videos": [
                {
                    "event_id": event.event_id,
                    **_event_media(device, event, titles.title(event)).as_dict(
                        parent=False
                    ),
                }
                for event in page
            ],
        },
    )


def _page_start(events: list[Event], after_event_id: int | None) -> int:
    """Return the index of the first event after the one with an ID."""
    if after_event_id is None:
        return 0
    return next(
        (
            index
            for index, event in enumerate(events, start=1)
            if event.event_id == after_event_id
        ),
        len(events),
    )


def _event_media(device: Device, event: Event, title: str) -> BrowseMediaSource:
    """Return the media item of an event."""
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=f"{device.device_id}/{event.event_id}",
        media_class=MediaClass.VIDEO,
        media_content_type=VIDEO_MIME_TYPE,
        title=title,
        can_play=True,
        can_expand=False,
        thumbnail=(
            f"{THUMB_BASEURL}{device.device_id}/{event.event_id}/"
            f"{event.thumbnail_frame}"
        ),
    )


async def _async_recent_events(
    entry: OnlyCatConfigEntry, device: Device
) -> list[Event]:
    """Return the recent events of a flap, newest first."""
    try:
        return await entry.runtime_data.event_store.get_history(
            device.device_id
        ).async_recent_events()
    except OnlyCatApiClientError as err:
        msg = f"Cannot get the events of {device.device_id}: {err}"
        raise Unresolvable(msg) from err


@dataclass
class _Titles:
    """Builds the titles of the events of a flap."""

    entry: OnlyCatConfigEntry
    device: Device
    labels: dict[str, str]
    pet_names: dict[str, str]
    starred: set[int]
    summaries: dict[int, EventSummary] = field(default_factory=dict)

    async def async_load_summaries(self, events: list[Event]) -> None:
        """Load the summaries of events, which tell whether a visit was blocked."""
        history = self.entry.runtime_data.event_store.get_history(self.device.device_id)
        self.summaries |= await history.async_summaries(events)

    def is_unknown_animal(self, event: Event) -> bool:
        """
        Return whether an animal without a known chip came from outside.

        A chip that is read next to the one of a known pet is a misreading.
        """
        return (
            event.event_trigger_source == EventTriggerSource.OUTDOOR_MOTION
            and event.effective_classification != EventClassification.HUMAN_ACTIVITY
            and not any(rfid in self.pet_names for rfid in event.rfid_codes or [])
        )

    def event_labels(self, event: Event) -> list[str]:
        """Return the keys of the labels of an event."""
        labels = []
        if self.is_unknown_animal(event):
            labels.append("unknown_animal")
        classification = event.effective_classification
        if classification not in (None, EventClassification.UNKNOWN):
            labels.append(classification.name.lower())
        summary = self.summaries.get(event.event_id)
        if summary and any(
            subevent.action == SubEventAction.DENY for subevent in summary.subevents
        ):
            labels.append("blocked")
        if event.event_id in self.starred:
            labels.append("starred")
        return labels

    def title(self, event: Event) -> str:
        """Return the title of an event: its local time, visitors and labels."""
        parts = [
            dt_util.as_local(event.timestamp).strftime("%Y-%m-%d %H:%M:%S")
            if event.timestamp
            else f"Event {event.event_id}"
        ]
        rfid_codes = event.rfid_codes or []
        parts.extend(
            [self.pet_names[rfid] for rfid in rfid_codes if rfid in self.pet_names]
            or rfid_codes
        )
        parts.extend(self.labels[key] for key in self.event_labels(event))
        return " · ".join(parts)


async def _async_labels(hass: HomeAssistant) -> dict[str, str]:
    """Return the title labels in the language of Home Assistant."""
    translations = await async_get_translations(
        hass, hass.config.language, "common", {DOMAIN}
    )
    return {
        key: translations.get(f"component.{DOMAIN}.common.media_{key}", default)
        for key, default in LABELS.items()
    }


def _pet_names(entry: OnlyCatConfigEntry) -> dict[str, str]:
    """Return the names of the pets that have one, by chip."""
    return {
        pet.rfid_code: pet.label
        for pet in entry.runtime_data.event_store.get_pets()
        if pet.label and pet.label != pet.rfid_code
    }


async def _async_titles(
    hass: HomeAssistant, entry: OnlyCatConfigEntry, device: Device
) -> _Titles:
    """Return the builder for the titles."""
    return _Titles(
        entry=entry,
        device=device,
        labels=await _async_labels(hass),
        pet_names=_pet_names(entry),
        starred=await entry.runtime_data.event_store.get_history(
            device.device_id
        ).async_starred(),
    )


class OnlyCatVideoView(HomeAssistantView):
    """
    Play the video of an event.

    It is downloaded to the media folder first. If this is switched off or not
    possible, it is passed through from the OnlyCat gateway, with range requests.
    """

    url = PROXY_URL
    name = "api:onlycat:video"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the view."""
        self.hass = hass

    async def _async_stored(self, device_id: str, event_id: int) -> Path | None:
        """Return the file of a video, or None if it cannot be stored."""
        if (found := _find_device(self.hass, device_id)) is None:
            return None
        entry, _ = found
        store = entry.runtime_data.video_store
        if not store.is_enabled:
            return None
        if (path := await store.async_get(device_id, event_id)) is not None:
            return path
        url, event = await async_get_video(self.hass, device_id, event_id)
        names = _pet_names(entry)
        path = await store.async_download(
            url,
            device_id,
            event,
            [names[rfid] for rfid in event.rfid_codes or [] if rfid in names],
        )
        if path is not None:
            entry.async_create_background_task(
                self.hass,
                store.async_cleanup(entry.runtime_data.event_store.async_starred),
                f"{DOMAIN}_video_cleanup",
            )
        return path

    async def get(
        self, request: web.Request, device_id: str, event_id: str
    ) -> web.StreamResponse:
        """Stream the video of an event."""
        try:
            if (path := await self._async_stored(device_id, int(event_id))) is not None:
                return web.FileResponse(
                    path, headers={hdrs.CONTENT_TYPE: VIDEO_MIME_TYPE}
                )
            url, _ = await async_get_video(self.hass, device_id, int(event_id))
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
            pass
        return response
