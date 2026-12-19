"""Tests of the OnlyCat media source and video proxy."""

from http import HTTPStatus
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_source import MediaSourceItem, Unresolvable

from custom_components.onlycat.data.device import Device
from custom_components.onlycat.data.pet import Pet
from custom_components.onlycat.media_source import (
    DATA_VIDEO_URLS,
    OnlyCatMediaSource,
    OnlyCatVideoView,
)

DEVICE_ID = "OC-00000000001"
VIDEO_URL = f"https://gateway.onlycat.com/sharing/video/{DEVICE_ID}/2?t=token"

DEVICE_EVENTS = [
    {"deviceId": DEVICE_ID, "eventId": 1, "timestamp": "2026-12-18T10:00:00Z"},
    {
        "deviceId": DEVICE_ID,
        "eventId": 2,
        "timestamp": "2026-12-19T10:00:00Z",
        "frameCount": 40,
        "posterFrameIndex": 7,
        "eventClassification": 1,
        "rfidCodes": ["123"],
    },
]
FINISHED_EVENT = {
    "deviceId": DEVICE_ID,
    "eventId": 2,
    "frameCount": 40,
    "accessToken": "token",
}
RUNNING_EVENT = {"deviceId": DEVICE_ID, "eventId": 2, "accessToken": "token"}


def make_hass(replies: dict[str, Any]) -> MagicMock:
    """Return hass with one loaded entry whose API answers with replies."""
    client = MagicMock()

    def reply(event: str, data: dict, **_: object) -> Any:
        """Answer with the reply of the event, or of the requested event ID."""
        answer = replies[event]
        return answer(data) if callable(answer) else answer

    client.send_message = AsyncMock(side_effect=reply)
    event_store = MagicMock()
    event_store.get_pets.return_value = [
        Pet(rfid_code="123", location="home", last_seen=None, label="Mittens")
    ]
    entry = MagicMock()
    entry.runtime_data.client = client
    entry.runtime_data.event_store = event_store
    entry.runtime_data.devices = [Device(device_id=DEVICE_ID, description="Back door")]
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_loaded_entries.return_value = [entry]
    return hass


def item(hass: MagicMock, identifier: str) -> MediaSourceItem:
    """Return a media source item of the OnlyCat source."""
    return MediaSourceItem(hass, "onlycat", identifier, None)


@pytest.mark.asyncio
async def test_browse_lists_the_flaps() -> None:
    """The root has one folder per flap."""
    hass = make_hass({})
    result = await OnlyCatMediaSource(hass).async_browse_media(item(hass, ""))

    assert [child.identifier for child in result.children] == [DEVICE_ID]
    assert result.children[0].title == "Back door"


@pytest.mark.asyncio
async def test_browse_lists_events_newest_first() -> None:
    """A flap lists its events newest first, with thumbnail and pets."""
    hass = make_hass({"getDeviceEvents": DEVICE_EVENTS})
    result = await OnlyCatMediaSource(hass).async_browse_media(item(hass, DEVICE_ID))

    latest, newest, oldest = result.children
    assert latest.identifier == f"{DEVICE_ID}/latest"
    assert latest.can_play
    assert latest.thumbnail == newest.thumbnail
    assert newest.identifier == f"{DEVICE_ID}/2"
    assert oldest.identifier == f"{DEVICE_ID}/1"
    assert newest.can_play
    assert "Mittens" in newest.title
    assert "Clear" in newest.title
    assert newest.thumbnail.endswith(f"/{DEVICE_ID}/2/7")
    # The listeners must not see old events as the newest event of the flap
    hass.config_entries.async_loaded_entries.return_value[
        0
    ].runtime_data.client.send_message.assert_awaited_once_with(
        "getDeviceEvents",
        {"deviceId": DEVICE_ID, "subscribe": False},
        notify_listeners=False,
    )


@pytest.mark.asyncio
async def test_resolve_returns_the_proxy_url() -> None:
    """A finished event resolves to the proxy, without the token."""
    hass = make_hass({"getEvent": FINISHED_EVENT})
    media = await OnlyCatMediaSource(hass).async_resolve_media(
        item(hass, f"{DEVICE_ID}/2")
    )

    assert media.url == f"/api/onlycat/video/{DEVICE_ID}/2"
    assert media.mime_type == "video/mp4"
    assert "token" not in media.url
    assert hass.data[DATA_VIDEO_URLS][(DEVICE_ID, 2)] == VIDEO_URL


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identifier", "replies"),
    [
        (f"{DEVICE_ID}/2", {"getEvent": RUNNING_EVENT}),
        (f"{DEVICE_ID}/2", {"getEvent": {"deviceId": DEVICE_ID, "eventId": 2}}),
        ("OC-99999999999/2", {}),
        (DEVICE_ID, {}),
        (f"{DEVICE_ID}/abc", {}),
    ],
)
async def test_resolve_fails_without_a_playable_video(
    identifier: str, replies: dict[str, Any]
) -> None:
    """Running events, missing tokens and bad identifiers do not resolve."""
    hass = make_hass(replies)
    with pytest.raises(Unresolvable):
        await OnlyCatMediaSource(hass).async_resolve_media(item(hass, identifier))


@pytest.mark.asyncio
async def test_latest_resolves_to_the_newest_event() -> None:
    """The latest alias plays the newest event, under its own event ID."""
    hass = make_hass({"getDeviceEvents": DEVICE_EVENTS, "getEvent": FINISHED_EVENT})
    media = await OnlyCatMediaSource(hass).async_resolve_media(
        item(hass, f"{DEVICE_ID}/latest")
    )

    assert media.url == f"/api/onlycat/video/{DEVICE_ID}/2"


@pytest.mark.asyncio
async def test_latest_skips_an_event_that_is_still_recording() -> None:
    """While the newest event is recording, the latest alias plays the one before."""

    def get_event(data: dict) -> dict:
        if data["eventId"] == 2:  # noqa: PLR2004
            return RUNNING_EVENT
        return {**FINISHED_EVENT, "eventId": 1}

    hass = make_hass({"getDeviceEvents": DEVICE_EVENTS, "getEvent": get_event})
    media = await OnlyCatMediaSource(hass).async_resolve_media(
        item(hass, f"{DEVICE_ID}/latest")
    )

    assert media.url == f"/api/onlycat/video/{DEVICE_ID}/1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("identifier", "replies"),
    [
        (f"{DEVICE_ID}/latest", {"getDeviceEvents": []}),
        (
            f"{DEVICE_ID}/latest",
            {"getDeviceEvents": DEVICE_EVENTS, "getEvent": RUNNING_EVENT},
        ),
        ("OC-99999999999/latest", {}),
    ],
)
async def test_latest_fails_without_a_playable_event(
    identifier: str, replies: dict[str, Any]
) -> None:
    """Without events, or while none can play, the latest alias does not resolve."""
    hass = make_hass(replies)
    with pytest.raises(Unresolvable):
        await OnlyCatMediaSource(hass).async_resolve_media(item(hass, identifier))


class FakeUpstream:
    """Response of the gateway to a video request."""

    def __init__(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        """Set the status, body and headers."""
        self.status = status
        self.headers = headers
        self.content = self
        self._body = body

    async def iter_chunked(self, size: int) -> Any:
        """Yield the body in chunks."""
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]

    async def __aenter__(self) -> Self:
        """Enter the request context."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Leave the request context."""


@pytest.mark.asyncio
async def test_view_forwards_range_requests() -> None:
    """The proxy forwards the Range header and passes the partial body through."""
    hass = make_hass({"getEvent": FINISHED_EVENT})
    upstream = FakeUpstream(
        206,
        b"part",
        {"Content-Type": "video/mp4", "Content-Range": "bytes 0-3/100"},
    )
    request = MagicMock()
    request.headers = {"Range": "bytes=0-3"}
    written = []
    with (
        patch(
            "custom_components.onlycat.media_source.async_get_clientsession"
        ) as get_session,
        patch(
            "custom_components.onlycat.media_source.web.StreamResponse.prepare",
            new_callable=AsyncMock,
        ),
        patch(
            "custom_components.onlycat.media_source.web.StreamResponse.write",
            new_callable=AsyncMock,
            side_effect=written.append,
        ),
    ):
        get_session.return_value.get.return_value = upstream
        response = await OnlyCatVideoView(hass).get(request, DEVICE_ID, "2")

    assert get_session.return_value.get.call_args.args == (VIDEO_URL,)
    assert get_session.return_value.get.call_args.kwargs["headers"] == {
        "Range": "bytes=0-3"
    }
    assert response.status == HTTPStatus.PARTIAL_CONTENT
    assert response.headers["Content-Range"] == "bytes 0-3/100"
    assert written == [b"part"]


@pytest.mark.asyncio
async def test_view_drops_the_cached_url_when_the_gateway_refuses() -> None:
    """A refused request answers 502 and gets a new token next time."""
    hass = make_hass({"getEvent": FINISHED_EVENT})
    with patch(
        "custom_components.onlycat.media_source.async_get_clientsession"
    ) as get_session:
        get_session.return_value.get.return_value = FakeUpstream(403, b"", {})
        response = await OnlyCatVideoView(hass).get(MagicMock(), DEVICE_ID, "2")

    assert response.status == HTTPStatus.BAD_GATEWAY
    assert (DEVICE_ID, 2) not in hass.data[DATA_VIDEO_URLS]


@pytest.mark.asyncio
async def test_view_answers_404_for_a_running_event() -> None:
    """The gateway is not asked for the video of a running event."""
    hass = make_hass({"getEvent": RUNNING_EVENT})
    with patch(
        "custom_components.onlycat.media_source.async_get_clientsession"
    ) as get_session:
        response = await OnlyCatVideoView(hass).get(MagicMock(), DEVICE_ID, "2")

    assert response.status == HTTPStatus.NOT_FOUND
    get_session.return_value.get.assert_not_called()
