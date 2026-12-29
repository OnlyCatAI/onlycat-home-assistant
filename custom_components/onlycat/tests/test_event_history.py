"""Tests of the event history."""

import asyncio
import json
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.onlycat.api import OnlyCatApiClientCommunicationError
from custom_components.onlycat.data.event import Event, EventClassification
from custom_components.onlycat.data.event_history import (
    MAX_HISTORY_PAGES,
    REFRESH_INTERVAL,
    RELOAD_INTERVAL,
    RETRY_INTERVAL,
    EventHistory,
)
from custom_components.onlycat.data.event_summary import EventSummary

DEVICE_ID = "OC-00000000001"


def raw_event(number: int, **values: Any) -> dict[str, Any]:
    """Return a finished event of the event list."""
    return {
        "deviceId": DEVICE_ID,
        "eventId": number,
        "globalId": 1000 + number,
        "timestamp": f"2026-12-20T{number // 60:02}:{number % 60:02}:00Z",
        "frameCount": 40,
        **values,
    }


class FakeApi:
    """The event list of OnlyCat, with pages of 50 events."""

    def __init__(self, count: int) -> None:
        """Create events."""
        self.events = {n: raw_event(n) for n in range(1, count + 1)}
        self.starred: set[int] = set()
        self.online = True
        self.send_message = AsyncMock(side_effect=self._reply)

    async def _reply(self, request: str, data: dict, **_: Any) -> Any:
        if not self.online:
            raise OnlyCatApiClientCommunicationError
        if request == "getEventSummary":
            return {**data, "processedFrameCount": 40, "subevents": []}
        before = data.get("beforeGlobalId", 1_000_000)
        return [
            event
            for number, event in sorted(self.events.items(), reverse=True)
            if event["globalId"] < before
            and (request != "getEvents" or number in self.starred)
        ][:50]

    def count(self) -> int:
        """Return the number of requests since the last call."""
        count = self.send_message.await_count
        self.send_message.reset_mock()
        return count


@pytest.fixture
def clock() -> Generator[AsyncMock]:
    """Control the time."""
    with patch(
        "custom_components.onlycat.data.event_history.time.monotonic",
        return_value=1_000_000.0,
    ) as mock:
        yield mock


async def ids(history: EventHistory) -> list[int]:
    """Return the event IDs of the history."""
    return [event.event_id for event in await history.async_events()]


@pytest.mark.asyncio
async def test_all_pages_are_loaded_once(clock: AsyncMock) -> None:
    """The list is loaded at the first use, and then kept."""
    api = FakeApi(170)
    history = EventHistory(api, DEVICE_ID)
    assert await ids(history) == list(range(170, 0, -1))
    assert api.count() > 1
    clock.return_value += REFRESH_INTERVAL - 1
    assert len(await ids(history)) == len(api.events)
    assert api.count() == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_only_the_newest_pages_are_loaded() -> None:
    """A flap with many events does not cause more requests."""
    api = FakeApi(MAX_HISTORY_PAGES * 50 + 120)
    history = EventHistory(api, DEVICE_ID)
    newest = list(range(len(api.events), 120, -1))

    assert await ids(history) == newest
    assert api.count() == MAX_HISTORY_PAGES


def restart(api: FakeApi, history: EventHistory) -> EventHistory:
    """Return a new history with the stored data of another one."""
    stored = json.loads(json.dumps(history.dump()))
    history = EventHistory(api, DEVICE_ID)
    history.restore(stored)
    return history


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_older_pages_are_loaded_on_demand_until_the_first_event() -> None:
    """Each request for older events loads one page, without gaps."""
    api = FakeApi(MAX_HISTORY_PAGES * 50 + 120)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    api.count()
    await history.async_load_older()
    assert await ids(history) == list(range(len(api.events), 70, -1))
    assert api.count() == 1
    while history.has_older:
        await history.async_load_older()
    assert await ids(history) == list(range(len(api.events), 0, -1))
    api.count()
    await history.async_load_older()
    assert api.count() == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_failed_load_continues_where_it_stopped() -> None:
    """Pages that were loaded before a failure are not loaded again."""
    api = FakeApi(400)
    history = EventHistory(api, DEVICE_ID)
    reply = api.send_message.side_effect
    good_pages = 5

    async def fail_later(*args: Any, **kwargs: Any) -> Any:
        api.online = api.send_message.await_count <= good_pages
        return await reply(*args, **kwargs)

    api.send_message.side_effect = fail_later
    with pytest.raises(OnlyCatApiClientCommunicationError):
        await history.async_events()
    api.send_message.side_effect = reply
    api.online = True
    api.count()

    assert await ids(history) == list(range(400, 0, -1))
    assert api.count() == 400 // 50 - good_pages + 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_restart_requests_only_what_is_new() -> None:
    """Stored events and summaries are used, and missed events are added."""
    api = FakeApi(300)
    api.events[7].update(eventManualClassification=0, rfidCodes=["123"])
    history = EventHistory(api, DEVICE_ID)
    before = await history.async_events()
    summaries = await history.async_summaries(before)
    for number in range(301, 304):
        api.events[number] = raw_event(number)
    history.add_event(Event.from_api_response(api.events[303]))
    history = restart(api, history)
    api.count()

    events = await history.async_events()
    assert [event.event_id for event in events] == list(range(303, 0, -1))
    assert api.count() == 1
    assert events[3:] == before[:]
    assert (await history.async_summaries(events[3:])).keys() == summaries.keys()
    assert api.count() == 0
    assert not history.has_older


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_summary_is_the_same_after_a_restart() -> None:
    """What happened at the flap is stored."""
    api = FakeApi(1)
    history = EventHistory(api, DEVICE_ID)
    events = await history.async_events()
    subevent = {"action": "DENY", "direction": "INWARD", "rfidCode": None}
    history.add_summary(
        EventSummary.from_api_response(
            {**api.events[1], "processedFrameCount": 40, "subevents": [subevent]}
        )
    )
    history = restart(api, history)
    api.count()
    restored = (await history.async_summaries(events))[1]
    assert restored.is_final_for(events[0])
    assert restored.subevents[0].summary_key == "deny.inward"
    assert restored.subevents[0].rfid_code is None
    assert api.count() == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_stored_data_has_no_access_tokens() -> None:
    """The tokens of the videos are not written to the disk."""
    api = FakeApi(2)
    api.events[1]["accessToken"] = "secret-token"
    history = EventHistory(api, DEVICE_ID)
    await history.async_events()
    assert "secret-token" not in json.dumps(history.dump())


@pytest.mark.asyncio
async def test_daily_check_keeps_the_older_events(clock: AsyncMock) -> None:
    """The newest pages are checked, and events behind them are not requested."""
    count = MAX_HISTORY_PAGES * 50 + 120
    api = FakeApi(count)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    while history.has_older:
        await history.async_load_older()
    gone = 500
    del api.events[gone]
    api.count()
    clock.return_value += RELOAD_INTERVAL + 1

    assert await ids(history) == [n for n in range(count, 0, -1) if n != gone]
    assert api.count() == MAX_HISTORY_PAGES
    assert not history.has_older


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_no_gap_after_a_very_long_absence() -> None:
    """If more was missed than is loaded at once, the rest follows on demand."""
    api = FakeApi(60)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    count = MAX_HISTORY_PAGES * 50 + 200
    api.events |= {n: raw_event(n) for n in range(61, count + 1)}
    history = restart(api, history)
    history.add_event(Event.from_api_response(api.events[count]))

    assert await ids(history) == list(range(count, 200, -1))
    while history.has_older:
        await history.async_load_older()
    assert await ids(history) == list(range(count, 0, -1))


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_update_of_an_older_event_leaves_no_gap() -> None:
    """An event that is older than the known ones waits for its neighbours."""
    api = FakeApi(MAX_HISTORY_PAGES * 50 + 120)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    old = 5
    history.add_event(Event.from_api_response(api.events[old]))
    assert old not in await ids(history)
    while history.has_older:
        await history.async_load_older()
    assert old in await ids(history)


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_simultaneous_callers_share_the_requests() -> None:
    """Two cards that open at the same time load everything only once."""
    api = FakeApi(60)
    reply = api.send_message.side_effect

    async def slow(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0)
        return await reply(*args, **kwargs)

    api.send_message.side_effect = slow
    history = EventHistory(api, DEVICE_ID)
    events, again = await asyncio.gather(history.async_events(), history.async_events())
    assert events == again
    pages = 3
    assert api.count() == pages

    first, second = await asyncio.gather(
        history.async_summaries(events), history.async_summaries(events[:30])
    )
    assert first.keys() == api.events.keys()
    assert second.keys() == {event.event_id for event in events[:30]}
    assert api.count() == len(events)


@pytest.mark.asyncio
async def test_refresh_reads_only_the_newest_page(clock: AsyncMock) -> None:
    """Corrections and deletions in the newest page are found after an hour."""
    api = FakeApi(170)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    api.count()
    corrected, deleted = 160, 165
    api.events[corrected]["eventManualClassification"] = 3
    api.events[deleted]["deletedAt"] = "2026-12-21T10:00:00Z"
    clock.return_value += REFRESH_INTERVAL
    events = {event.event_id: event for event in await history.async_events()}

    assert api.count() == 1
    assert deleted not in events
    classification = events[corrected].effective_classification
    assert classification == EventClassification.CONTRABAND


@pytest.mark.asyncio
async def test_all_events_are_reloaded_after_a_day(clock: AsyncMock) -> None:
    """An old event that is gone disappears with the daily reload."""
    api = FakeApi(170)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    gone = 5
    del api.events[gone]
    clock.return_value += RELOAD_INTERVAL + 1

    assert gone not in await ids(history)


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_missed_events_are_loaded_after_a_lost_connection() -> None:
    """A gap of several pages is closed, also behind a pushed event."""
    api = FakeApi(100)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    for number in range(101, 221):
        api.events[number] = raw_event(number)
    history.mark_stale()
    history.add_event(Event.from_api_response(api.events[220]))

    assert await ids(history) == list(range(220, 0, -1))


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_event_pushed_while_loading_is_kept() -> None:
    """The list does not overwrite what was pushed in the meantime."""
    api = FakeApi(60)
    history = EventHistory(api, DEVICE_ID)
    reply = api.send_message.side_effect

    async def push(request: str, data: dict, **kwargs: Any) -> Any:
        answer = await reply(request, data, **kwargs)
        history.add_event(Event.from_api_response(raw_event(61)))
        history.add_event(Event.from_api_response(raw_event(61, frameCount=99)))
        return answer

    api.send_message.side_effect = push

    events = await history.async_events()
    assert (events[0].event_id, events[0].frame_count) == (61, 99)
    assert len(events) == len(api.events) + 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_connection_lost_while_loading_refreshes_again() -> None:
    """Going stale during a load is not forgotten when the load ends."""
    api = FakeApi(10)
    history = EventHistory(api, DEVICE_ID)
    reply = api.send_message.side_effect

    async def lose(request: str, data: dict, **kwargs: Any) -> Any:
        history.mark_stale()
        return await reply(request, data, **kwargs)

    api.send_message.side_effect = lose
    await ids(history)
    await history.async_starred()
    api.send_message.side_effect = reply
    api.count()
    await ids(history)
    assert api.count() == 1
    await history.async_starred()
    assert api.count() > 0
    await ids(history)
    await history.async_starred()
    assert api.count() == 0


@pytest.mark.asyncio
async def test_known_events_stay_available_offline(clock: AsyncMock) -> None:
    """Without a connection the known events and stars are used."""
    api = FakeApi(60)
    api.starred = {7}
    history = EventHistory(api, DEVICE_ID)
    api.online = False
    with pytest.raises(OnlyCatApiClientCommunicationError):
        await history.async_events()
    api.online = True
    await ids(history)
    assert await history.async_starred() == {7}

    api.online = False
    clock.return_value += RELOAD_INTERVAL + 1
    api.count()
    for _ in range(3):
        assert len(await ids(history)) == len(api.events)
        assert await history.async_starred() == {7}
    assert api.count() == len(["events", "starred"])

    api.online = True
    api.starred = {8}
    clock.return_value += RETRY_INTERVAL + 1
    del api.events[1]
    assert 1 not in await ids(history)
    assert await history.async_starred() == {8}


@pytest.mark.asyncio
async def test_error_reply_does_not_clear_the_history(clock: AsyncMock) -> None:
    """A reply that is no list counts as a failure."""
    api = FakeApi(10)
    history = EventHistory(api, DEVICE_ID)
    await ids(history)
    api.send_message.side_effect = None
    api.send_message.return_value = {"code": 500}
    clock.return_value += RELOAD_INTERVAL + 1

    assert len(await ids(history)) == len(api.events)


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_pushed_summary_needs_no_request() -> None:
    """A pushed summary is used, and a provisional one is dropped when stale."""
    api = FakeApi(1)
    history = EventHistory(api, DEVICE_ID)
    events = await history.async_events()
    history.add_summary(
        EventSummary(device_id=DEVICE_ID, event_id=1, processed_frame_count=10)
    )
    api.count()
    assert not (await history.async_summaries(events))[1].is_final_for(events[0])
    assert api.count() == 0

    history.mark_stale()
    assert (await history.async_summaries(events))[1].is_final_for(events[0])
    assert api.count() == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("clock")
async def test_unfinished_summary_of_an_event_without_time_is_kept() -> None:
    """Very old events have no time, and a summary that never gets final."""
    api = FakeApi(1)
    api.events[1].update(timestamp=None, frameCount=125)
    history = EventHistory(api, DEVICE_ID)
    events = await history.async_events()
    api.count()
    await history.async_summaries(events)
    assert api.count() == 1
    await history.async_summaries(events)
    assert api.count() == 0
