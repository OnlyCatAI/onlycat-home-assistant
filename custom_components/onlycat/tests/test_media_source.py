"""Tests of the OnlyCat media source and video proxy."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaClass, SearchMediaQuery
from homeassistant.components.media_source import MediaSourceItem, Unresolvable
from homeassistant.config_entries import ConfigEntryState

from custom_components.onlycat.api import OnlyCatApiClientCommunicationError
from custom_components.onlycat.data.device import Device
from custom_components.onlycat.data.event_history import MAX_HISTORY_PAGES
from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.pet import Pet
from custom_components.onlycat.media_source import (
    DATA_VIDEO_URLS,
    LABELS,
    MAX_OLDER_PAGES,
    OnlyCatMediaSource,
    OnlyCatVideoView,
    websocket_videos,
)
from custom_components.onlycat.video_store import VideoStore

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


@pytest.fixture(autouse=True)
def translations() -> Generator[AsyncMock]:
    """Answer with no translations, which leaves the English labels."""
    with patch(
        "custom_components.onlycat.media_source.async_get_translations",
        new_callable=AsyncMock,
        return_value={},
    ) as mock:
        yield mock


def make_hass(replies: dict[str, Any]) -> MagicMock:
    """Return hass with one loaded entry whose API answers with replies."""
    client = MagicMock()

    def reply(event: str, data: dict, **_: object) -> Any:
        """Answer with the reply of the event, or of the requested event ID."""
        answer = replies.get(event) if event == "getEvents" else replies[event]
        return answer(data) if callable(answer) else answer

    client.send_message = AsyncMock(side_effect=reply)
    event_store = EventStore(client)
    event_store.add_pet(
        Pet(rfid_code="123", location="home", last_seen=None, label="Mittens")
    )
    entry = MagicMock()
    entry.runtime_data.client = client
    entry.runtime_data.event_store = event_store
    entry.runtime_data.video_store = VideoStore(MagicMock(), "entry", 0)
    entry.runtime_data.devices = [Device(device_id=DEVICE_ID, description="Back door")]
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_loaded_entries.return_value = [entry]
    return hass


def get_send_message(hass: MagicMock) -> AsyncMock:
    """Return the mocked send_message of the API client."""
    entry = hass.config_entries.async_loaded_entries.return_value[0]
    return entry.runtime_data.client.send_message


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
    hass = make_hass({"getDeviceEvents": DEVICE_EVENTS, "getEventSummary": None})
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
    send_message = get_send_message(hass)
    send_message.assert_any_await(
        "getDeviceEvents",
        {"deviceId": DEVICE_ID, "subscribe": False},
        notify_listeners=False,
    )
    for call in send_message.await_args_list:
        assert call.args[1]["subscribe"] is False
        assert call.kwargs == {"notify_listeners": False}


def flap_event(classification: int, rfid_codes: list[str]) -> dict[str, Any]:
    """Return a finished event of the event list."""
    return {
        "deviceId": DEVICE_ID,
        "eventId": 3,
        "timestamp": "2026-12-20T10:00:00Z",
        "frameCount": 40,
        "eventClassification": classification,
        "eventTriggerSource": 3,
        "rfidCodes": rfid_codes,
    }


def summary(action: str, rfid_code: str | None, frames: int = 40) -> dict[str, Any]:
    """Return an event summary with one inward subevent."""
    return {
        "deviceId": DEVICE_ID,
        "eventId": 3,
        "processedFrameCount": frames,
        "subevents": [{"action": action, "direction": "INWARD", "rfidCode": rfid_code}],
    }


async def browse_title(hass: MagicMock) -> str:
    """Return the title of the newest event, without its time."""
    result = await OnlyCatMediaSource(hass).async_browse_media(item(hass, DEVICE_ID))
    return result.children[1].title.partition(" · ")[2]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event", "event_summary", "title"),
    [
        (flap_event(1, ["123"]), summary("TRANSIT", "123"), "Mittens · Clear"),
        (flap_event(4, []), summary("PEEK", None), "Human activity"),
        (
            flap_event(3, ["123"]),
            summary("DENY", "123"),
            "Mittens · Contraband · Blocked",
        ),
        (flap_event(0, []), summary("DENY", None), "Unknown animal · Blocked"),
        (flap_event(0, []), summary("PEEK", None), "Unknown animal"),
        (
            flap_event(0, ["999"]),
            summary("DENY", "999"),
            "999 · Unknown animal · Blocked",
        ),
        (flap_event(1, ["752", "123"]), None, "Mittens · Clear"),
        ({**flap_event(0, []), "eventTriggerSource": 2}, None, ""),
        (
            {**flap_event(1, ["123"]), "eventManualClassification": 3},
            None,
            "Mittens · Contraband",
        ),
        ({**flap_event(3, ["123"]), "eventManualClassification": 0}, None, "Mittens"),
        (flap_event(3, ["123"]), None, "Mittens · Contraband"),
    ],
)
async def test_titles_name_what_can_be_filtered(
    event: dict[str, Any], event_summary: dict[str, Any] | None, title: str
) -> None:
    """The titles name human activity, contraband, strangers and blocked visits."""
    hass = make_hass({"getDeviceEvents": [event], "getEventSummary": event_summary})

    assert await browse_title(hass) == title


@pytest.mark.asyncio
async def test_titles_are_translated(translations: AsyncMock) -> None:
    """The labels are in the language of Home Assistant."""
    translations.return_value = {
        "component.onlycat.common.media_human_activity": "Menschliche Aktivität"
    }
    hass = make_hass({"getDeviceEvents": [flap_event(4, [])], "getEventSummary": None})

    assert await browse_title(hass) == "Menschliche Aktivität"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frames", "age", "requests"),
    [(40, timedelta(0), 1), (20, timedelta(0), 2), (20, timedelta(hours=2), 1)],
)
async def test_summaries_that_can_change_are_not_cached(
    frames: int, age: timedelta, requests: int
) -> None:
    """Only the provisional summary of a new event is requested every time."""
    timestamp = (datetime.now(UTC) - age).isoformat()
    hass = make_hass(
        {
            "getDeviceEvents": [{**flap_event(0, []), "timestamp": timestamp}],
            "getEventSummary": summary("DENY", None, frames),
        }
    )
    await browse_title(hass)
    await browse_title(hass)

    calls = [call.args[0] for call in get_send_message(hass).await_args_list]
    assert calls.count("getEventSummary") == requests


@pytest.mark.asyncio
async def test_browse_works_without_summaries() -> None:
    """Events are still listed when their summaries cannot be loaded."""

    def fail(_: dict) -> None:
        raise OnlyCatApiClientCommunicationError

    hass = make_hass(
        {"getDeviceEvents": [flap_event(3, ["123"])], "getEventSummary": fail}
    )

    assert await browse_title(hass) == "Mittens · Contraband"
    assert await browse_title(hass) == "Mittens · Contraband"
    calls = [call.args[0] for call in get_send_message(hass).await_args_list]
    assert calls.count("getEventSummary") == len(["first try", "second try"])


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
    assert hass.data[DATA_VIDEO_URLS][(DEVICE_ID, 2)][0] == VIDEO_URL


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


def make_history(count: int) -> tuple[MagicMock, list[dict[str, Any]]]:
    """Return hass with an API that pages through events, and the events."""
    events = [
        {**flap_event(1, ["123"]), "eventId": number, "globalId": 1000 + number}
        for number in range(1, count + 1)
    ]

    def list_page(data: dict) -> list[dict[str, Any]]:
        before = data.get("beforeGlobalId", 1_000_000)
        return [e for e in reversed(events) if e["globalId"] < before][:50]

    def get_summary(data: dict) -> dict[str, Any]:
        event = next(e for e in events if e["eventId"] == data["eventId"])
        action = "TRANSIT" if event["rfidCodes"] else "DENY"
        return {**summary(action, None), "eventId": data["eventId"]}

    hass = make_hass({"getDeviceEvents": list_page, "getEventSummary": get_summary})
    return hass, events


async def push_event(hass: MagicMock, event: dict[str, Any]) -> None:
    """Hand an event, and its summary, to the event store like OnlyCat does."""
    entry = hass.config_entries.async_loaded_entries.return_value[0]
    store = entry.runtime_data.event_store
    await store.on_get_event(event)
    await store.on_get_event_summary(
        {**summary("PEEK", None), "eventId": event["eventId"]}
    )


async def search(hass: MagicMock, query: str, **kwargs: Any) -> list[str]:
    """Return the event IDs of the search results."""
    result = await OnlyCatMediaSource(hass).async_search_media(
        item(hass, DEVICE_ID), SearchMediaQuery(search_query=query, **kwargs)
    )
    return [media.identifier.partition("/")[2] for media in result.result]


@pytest.mark.asyncio
async def test_search_finds_events_beyond_the_first_page() -> None:
    """All pages of events are searched, for every word of the query."""
    hass, events = make_history(170)
    events[4]["eventClassification"] = 4
    events[9].update(eventClassification=0, rfidCodes=[])

    assert await search(hass, "human ACTIVITY") == ["5"]
    assert await search(hass, "unknown animal") == ["10"]
    assert await search(hass, "blocked") == ["10"]
    assert await search(hass, "contraband") == []
    assert await search(hass, " ") == []
    assert await search(hass, "human", media_filter_classes=[MediaClass.MUSIC]) == []


@pytest.mark.asyncio
async def test_pushed_events_are_found_without_a_request() -> None:
    """The history is loaded once, and new events are added when pushed."""
    hass, _ = make_history(170)
    assert await search(hass, "human") == []
    send_message = get_send_message(hass)
    send_message.reset_mock()
    await push_event(hass, {**flap_event(4, []), "eventId": 171})

    assert await search(hass, "human") == ["171"]
    send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_reloading_the_card_sends_no_requests() -> None:
    """All filters of the card are answered from memory after the first time."""
    hass, _ = make_history(170)
    get_send_message(hass).reset_mock()
    first = [await get_page(hass), *[await get_page(hass, label=x) for x in LABELS]]
    assert get_send_message(hass).await_count > 0
    get_send_message(hass).reset_mock()
    again = [await get_page(hass), *[await get_page(hass, label=x) for x in LABELS]]

    assert again == first
    get_send_message(hass).assert_not_awaited()


@pytest.mark.asyncio
async def test_starred_events_can_be_searched() -> None:
    """Events starred in the OnlyCat app are labelled, those of other flaps not."""
    starred = [
        {**flap_event(1, ["123"]), "globalId": 1},
        {**flap_event(1, []), "eventId": 4, "deviceId": "OC-2", "globalId": 2},
    ]
    hass = make_hass(
        {
            "getDeviceEvents": [flap_event(1, ["123"])],
            "getEventSummary": None,
            "getEvents": starred,
        }
    )

    assert await browse_title(hass) == "Mittens · Clear · Starred"
    assert await search(hass, "starred") == ["3"]


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", ["", f"{DEVICE_ID}/2", "OC-99999999999"])
async def test_only_flaps_can_be_searched(identifier: str) -> None:
    """The list of flaps, single events and unknown flaps cannot be searched."""
    hass = make_hass({})
    with pytest.raises(Unresolvable):
        await OnlyCatMediaSource(hass).async_search_media(
            item(hass, identifier), SearchMediaQuery(search_query="human")
        )


async def get_error(hass: MagicMock, **msg: Any) -> str:
    """Return the error code of the videos command."""
    connection = MagicMock()
    await websocket_videos.__wrapped__(hass, connection, {"id": 1, "limit": 30, **msg})
    connection.send_result.assert_not_called()
    return connection.send_error.call_args.args[1]


async def get_page(hass: MagicMock, **msg: Any) -> dict[str, Any]:
    """Return the result of the videos command."""
    connection = MagicMock()
    await websocket_videos.__wrapped__(hass, connection, {"id": 1, "limit": 30, **msg})
    connection.send_error.assert_not_called()
    return connection.send_result.call_args.args[1]


@pytest.mark.asyncio
async def test_videos_are_paged_without_gaps() -> None:
    """All videos are reached page by page, also when a new event arrives."""
    hass, events = make_history(70)
    page = await get_page(hass)
    assert not page["has_older"]
    ids = [video["event_id"] for video in page["videos"]]
    assert page["total"] == len(events)
    assert page["device_id"] == DEVICE_ID
    await push_event(hass, {**flap_event(1, ["123"]), "eventId": 71})
    while page["has_more"]:
        page = await get_page(hass, after_event_id=ids[-1])
        ids += [video["event_id"] for video in page["videos"]]
        assert page["total"] == len(events) + 1

    assert sorted(ids) == list(range(1, 71))


@pytest.mark.asyncio
async def test_videos_are_filtered_by_label() -> None:
    """A label selects its events, and the total counts only those."""
    hass, events = make_history(170)
    for index in range(0, 80, 2):
        events[index]["eventClassification"] = 4
    page = await get_page(hass, label="human_activity")

    assert page["total"] == len(range(0, 80, 2))
    assert page["has_more"]
    assert all("Human activity" in video["title"] for video in page["videos"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "values"),
    [
        ("contraband", {"eventClassification": 3}),
        ("human_activity", {"eventClassification": 4}),
        ("unknown_animal", {"eventClassification": 0, "rfidCodes": []}),
        ("blocked", {"eventClassification": 0, "rfidCodes": []}),
    ],
)
async def test_every_filter_reaches_old_videos_by_scrolling(
    label: str, values: dict[str, Any]
) -> None:
    """Opening the card loads only the newest events, scrolling the others."""
    hass, events = make_history(MAX_HISTORY_PAGES * 50 + 700)
    events[2].update(values)
    events[-3].update(values)
    page = await get_page(hass, label=label)
    newest = len(events) - 2
    assert [video["event_id"] for video in page["videos"]] == [newest]
    assert page["has_older"]
    assert page["has_more"]
    page = await get_page(hass, label=label)
    assert page["total"] == 1

    ids = [newest]
    send_message = get_send_message(hass)
    while page["has_more"]:
        send_message.reset_mock()
        page = await get_page(
            hass, label=label, after_event_id=ids[-1], load_older=True
        )
        ids += [video["event_id"] for video in page["videos"]]
        requests = [call.args[0] for call in send_message.await_args_list]
        assert requests.count("getDeviceEvents") <= MAX_OLDER_PAGES
    assert ids == [newest, 3]


@pytest.mark.asyncio
async def test_blocked_visit_of_a_known_cat_is_found_once_it_was_listed() -> None:
    """The filter also uses the summaries that were loaded for the list."""
    hass, events = make_history(120)
    replies = get_send_message(hass).side_effect
    blocked = events[9]["eventId"]
    get_send_message(hass).side_effect = lambda event, data, **kwargs: (
        {**summary("DENY", "123"), "eventId": blocked}
        if event == "getEventSummary" and data["eventId"] == blocked
        else replies(event, data, **kwargs)
    )
    assert (await get_page(hass, label="blocked"))["total"] == 0
    await get_page(hass, limit=100, after_event_id=30)

    page = await get_page(hass, label="blocked")
    assert [video["event_id"] for video in page["videos"]] == [blocked]


@pytest.mark.asyncio
async def test_old_starred_videos_are_shown_at_once() -> None:
    """Starred events come from their own list, not from the older pages."""
    hass, events = make_history(MAX_HISTORY_PAGES * 50 + 700)
    replies = get_send_message(hass).side_effect
    get_send_message(hass).side_effect = lambda event, data, **kwargs: (
        [events[2]] if event == "getEvents" else replies(event, data, **kwargs)
    )
    page = await get_page(hass, label="starred")

    assert [video["event_id"] for video in page["videos"]] == [3]
    assert "Starred" in page["videos"][0]["title"]
    assert not page["has_more"]
    assert await search(hass, "starred") == ["3"]


@pytest.mark.asyncio
async def test_label_does_not_match_other_words_of_the_title(
    translations: AsyncMock,
) -> None:
    """A label selects by what an event is, not by the words in its title."""
    translations.return_value = {
        "component.onlycat.common.media_human_activity": "Mittens"
    }
    hass, events = make_history(3)
    events[0]["eventClassification"] = 4
    page = await get_page(hass, label="human_activity")

    assert [video["event_id"] for video in page["videos"]] == [1]


@pytest.mark.asyncio
async def test_videos_of_an_unknown_flap() -> None:
    """An unknown flap answers with an error."""
    hass = make_hass({})
    assert await get_error(hass, device_id="OC-2") == "not_found"


@pytest.mark.asyncio
async def test_server_offline_at_the_start() -> None:
    """While the integration waits for the server, this is no missing flap."""
    hass = make_hass({})
    hass.config_entries.async_loaded_entries.return_value = []
    hass.config_entries.async_entries.return_value = [
        MagicMock(state=ConfigEntryState.SETUP_RETRY)
    ]
    assert await get_error(hass) == "offline"


@pytest.mark.asyncio
async def test_known_videos_stay_when_the_server_goes_offline() -> None:
    """Only older videos cannot be loaded then, which is reported."""
    hass, events = make_history(MAX_HISTORY_PAGES * 50 + 100)
    before = await get_page(hass)
    get_send_message(hass).side_effect = OnlyCatApiClientCommunicationError
    entry = hass.config_entries.async_loaded_entries.return_value[0]
    entry.runtime_data.event_store.mark_histories_stale()

    assert await get_page(hass) == before
    last = len(events) - MAX_HISTORY_PAGES * 50 + 1
    assert await get_error(hass, after_event_id=last, load_older=True) == "offline"


@pytest.mark.asyncio
async def test_first_load_without_the_server() -> None:
    """Without any known event the card is told that OnlyCat is offline."""
    hass = make_hass({"getDeviceEvents": None})
    assert await get_error(hass) == "offline"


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
