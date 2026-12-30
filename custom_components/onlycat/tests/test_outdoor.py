"""Tests of the time the cats spend outside."""

import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.onlycat.api import OnlyCatApiClientCommunicationError
from custom_components.onlycat.data.device import Device
from custom_components.onlycat.data.event_history import MAX_HISTORY_PAGES
from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.outdoor import (
    DEFAULT_SHARE,
    MIN_ROUNDS,
    NEARBY_ROUNDS,
    Sighting,
    Timeline,
    build_timelines,
    count_periods,
    group_occasions,
)
from custom_components.onlycat.data.pet import Pet
from custom_components.onlycat.outdoor import (
    LEAD_TIME,
    PERIODS,
    period_bounds,
    websocket_outdoor,
)

DEVICE_ID = "OC-00000000001"
START = datetime(2026, 12, 1, 12, tzinfo=UTC)
ACTIONS = {
    "in": ("TRANSIT", "INWARD"),
    "out": ("TRANSIT", "OUTWARD"),
    "look in": ("PEEK", "INWARD"),
    "look out": ("PEEK", "OUTWARD"),
    "denied": ("DENY", "INWARD"),
}


def at(hours: float) -> datetime:
    """Return a time after the start."""
    return START + timedelta(hours=hours)


def see(*seen: tuple[float, str], cat: str = "A") -> list[Sighting]:
    """Return sightings from hours and actions."""
    return [Sighting.from_subevent(at(h), *ACTIONS[action], cat) for h, action in seen]


def timeline(*seen: tuple[float, str], now: float) -> Timeline:
    """Return the timeline of one cat."""
    return build_timelines(see(*seen), at(now))["A"]


def trips(result: Timeline) -> list[tuple[float, float | None, bool]]:
    """Return the trips in hours after the start."""
    return [
        (
            round((trip.start - START) / timedelta(hours=1), 3),
            trip.end and round((trip.end - START) / timedelta(hours=1), 3),
            trip.is_estimated,
        )
        for trip in result.trips
    ]


@pytest.mark.parametrize(
    ("seen", "expected"),
    [
        # Both ways through the flap
        ([(0, "in"), (1, "out"), (3, "in")], [(1, 3, False)]),
        # Left elsewhere: two entries in a row
        ([(0, "in"), (10, "in")], [(10 - 10 * DEFAULT_SHARE, 10, True)]),
        # Came back elsewhere: two exits in a row
        (
            [(0, "in"), (1, "out"), (11, "out"), (12, "in")],
            [(1, 1 + 10 * DEFAULT_SHARE, True), (11, 12, False)],
        ),
        # A look through the flap narrows down when the cat has left
        (
            [(0, "in"), (8, "look out"), (9, "look in"), (10, "in")],
            [(9 - DEFAULT_SHARE, 10, True)],
        ),
        # A denied entry shows that the cat is outside, too
        (
            [(0, "in"), (2, "denied"), (3, "in")],
            [(2 - 2 * DEFAULT_SHARE, 3, True)],
        ),
        # A look that contradicts everything else is a misreading
        ([(0, "in"), (4, "look in"), (8, "out"), (9, "in")], [(8, 9, False)]),
        # The same crossing seen twice
        ([(0, "in"), (1, "out"), (1.01, "out"), (3, "in")], [(1, 3, False)]),
        ([(0, "in"), (1, "out"), (3, "in"), (3.01, "in")], [(1, 3, False)]),
        # Out and right back in is no trip
        ([(0, "in"), (1, "out"), (1.01, "in")], []),
        # A cat may stay outside for days
        ([(0, "in"), (1, "out"), (73, "in")], [(1, 73, False)]),
    ],
)
def test_trips(
    seen: list[tuple[float, str]], expected: list[tuple[float, float, bool]]
) -> None:
    """Trips are measured, or estimated if the flap has missed one way."""
    result = timeline(*seen, now=seen[-1][0] + 1)
    assert trips(result) == [
        (round(start, 3), round(end, 3), estimated)
        for start, end, estimated in expected
    ]
    assert result.is_outside is False


def test_estimate_learns_from_complete_trips() -> None:
    """The habits of the cat determine the estimate: here 1 of 4 hours outside."""
    seen: list[tuple[float, str]] = []
    for index in range(MIN_ROUNDS):
        seen += [(index * 4, "in"), (index * 4 + 3, "out")]
    end = MIN_ROUNDS * 4
    seen += [(end, "in"), (end + 8, "in")]
    start, _, is_estimated = trips(timeline(*seen, now=end + 9))[-1]

    assert is_estimated
    assert end + 8 - start == pytest.approx(8 / 4, abs=0.2)


def test_estimate_follows_the_season() -> None:
    """Only rounds of the same time count: the cat stays in when it is cold."""
    seen: list[tuple[float, str]] = []
    for hours_outside in (3, 1):
        start = len(seen) * 2
        for index in range(start, start + NEARBY_ROUNDS * 4, 4):
            seen += [(index, "in"), (index + 4 - hours_outside, "out")]
    end = len(seen) * 2
    seen += [(end, "in"), (end + 8, "in")]
    start, _, _ = trips(timeline(*seen, now=end + 9))[-1]

    assert end + 8 - start == pytest.approx(8 / 4, abs=0.2)


def test_estimate_uses_the_same_season_of_the_last_year() -> None:
    """In a new winter, the last winter tells more than the last weeks."""
    seen: list[tuple[float, str]] = []
    # 1 of 4 hours outside in December, 3 of 4 in the autumn after it
    for first_day, hours_outside in ((0, 1), (300, 3)):
        for index in range(NEARBY_ROUNDS * 2):
            start = first_day * 24 + index * 4
            seen += [(start, "in"), (start + 4 - hours_outside, "out")]
        seen.append((first_day * 24 + NEARBY_ROUNDS * 8, "in"))
    end = 366 * 24
    seen += [(end, "in"), (end + 4, "in")]
    start, _, is_estimated = trips(timeline(*seen, now=end + 5))[-1]

    assert is_estimated
    assert end + 4 - start == pytest.approx(1, abs=0.2)


def test_estimate_follows_the_time_of_day() -> None:
    """A cat that spends the nights outside is not outside all day, too."""
    seen: list[tuple[float, str]] = []
    # In for 12 hours by day, with half an hour outside; out all night
    for day in range(MIN_ROUNDS + 2):
        start = day * 24
        seen += [(start, "in"), (start + 11.5, "out"), (start + 12, "in")]
        seen += [(start + 12.5, "out")]
    end = (MIN_ROUNDS + 2) * 24
    by_day = trips(timeline(*seen, (end, "in"), (end + 12, "in"), now=end + 13))[-1]
    by_night = trips(
        timeline(
            *seen,
            (end, "in"),
            (end + 11.5, "out"),
            (end + 12, "in"),
            (end + 24, "in"),
            now=end + 25,
        )
    )[-1]

    half = 12 / 2
    assert by_day[1] - by_day[0] < half / 2
    assert by_night[1] - by_night[0] > half * 1.5


def test_current_trip_is_open() -> None:
    """A cat that is outside now has a trip without an end."""
    result = timeline((0, "in"), (1, "out"), now=3)

    assert trips(result) == [(1, None, False)]
    assert (result.is_outside, result.since) == (True, at(1))


def test_missing_cat_is_unknown() -> None:
    """After a long time without a sign nothing is claimed."""
    result = timeline((0, "in"), (1, "out"), now=100)

    assert result.is_outside is None
    assert result.unknown == [(at(1), at(100))]
    assert trips(result) == []


def test_long_gap_is_not_estimated() -> None:
    """A holiday without the cat is no time outside, and no data."""
    result = timeline((0, "in"), (200, "in"), (201, "out"), (202, "in"), now=203)

    assert result.unknown == [(at(0), at(200))]
    assert trips(result) == [(201, 202, False)]
    (period,) = count_periods(result, [at(0), at(203)], at(203))
    assert period.covered == timedelta(hours=3).total_seconds()


def test_cats_are_independent() -> None:
    """Each cat has its own trips, and one that never crosses has none."""
    sightings = [
        *see((0, "in"), (1, "out"), (3, "in")),
        *see((0.5, "in"), (2, "out"), (4, "in"), cat="B"),
        *see((1, "denied"), (2, "denied"), cat="neighbour"),
    ]
    result = build_timelines(sightings, at(5))

    assert set(result) == {"A", "B"}
    assert trips(result["A"]) == [(1, 3, False)]
    assert trips(result["B"]) == [(2, 4, False)]


def test_trip_is_split_between_the_days() -> None:
    """The time counts for each day, the trip for the day it started."""
    result = timeline((0, "in"), (10, "out"), (16, "in"), now=36)
    first, second = count_periods(result, [at(-12), at(12), at(36)], at(36))

    assert (first.outside, first.trips) == (2 * 3600, 1)
    assert (second.outside, second.trips) == (4 * 3600, 0)
    assert first.covered == 12 * 3600


def test_tries_with_the_same_prey_are_one_catch() -> None:
    """A refused cat tries again, and a later prey is a new one."""
    catches = group_occasions([at(0.1), at(0), at(0.5), at(5), at(5.5)])

    assert [(catch.time, catch.events) for catch in catches] == [
        (at(0), 3),
        (at(5), 1),
        (at(5.5), 1),
    ]


@pytest.fixture
def zurich() -> Generator[None]:
    """Use a time zone with daylight saving time."""
    with patch(
        "homeassistant.util.dt.DEFAULT_TIME_ZONE", ZoneInfo("Europe/Zurich")
    ) as zone:
        yield zone


@pytest.mark.usefixtures("zurich")
@pytest.mark.parametrize(
    ("period", "offset", "first", "last", "bars"),
    [
        ("day", 0, "2026-03-29", "2026-03-30", 23),
        ("day", -1, "2026-03-28", "2026-03-29", 24),
        ("week", 0, "2026-03-23", "2026-03-30", 7),
        ("week", -13, "2025-12-22", "2025-12-29", 7),
        ("month", 0, "2026-03-01", "2026-04-01", 31),
        ("month", -3, "2025-12-01", "2026-01-01", 31),
        ("year", -1, "2025-01-01", "2026-01-01", 12),
    ],
)
def test_periods_are_local(
    period: str, offset: int, first: str, last: str, bars: int
) -> None:
    """The bars start at local midnight, also when the clocks change."""
    bounds = period_bounds(period, offset, datetime(2026, 3, 29, 15, tzinfo=UTC))

    assert len(bounds) == bars + 1
    assert bounds[0].isoformat().startswith(f"{first}T00:00:00")
    assert bounds[-1].isoformat().startswith(f"{last}T00:00:00")


def make_hass(count: int) -> tuple[MagicMock, AsyncMock, dict[str, Any]]:
    """Return hass with a cat that is outside every other hour."""
    now = datetime.now(UTC)
    events = {
        number: {
            "deviceId": DEVICE_ID,
            "eventId": number,
            "globalId": number,
            "timestamp": (now - timedelta(hours=count - number + 2)).isoformat(),
            "frameCount": 10,
        }
        for number in range(1, count + 1)
    }

    async def reply(request: str, data: dict, **_: Any) -> Any:
        if request == "getEventSummary":
            direction = "OUTWARD" if data["eventId"] % 2 else "INWARD"
            subevent = {"action": "TRANSIT", "direction": direction, "rfidCode": "1"}
            return {**data, "processedFrameCount": 10, "subevents": [subevent]}
        before = data.get("beforeGlobalId", count + 1)
        return [events[number] for number in range(before - 1, 0, -1)][:50]

    client = MagicMock()
    client.send_message = AsyncMock(side_effect=reply)
    entry = MagicMock(entry_id="entry")
    entry.runtime_data.event_store = EventStore(client)
    entry.runtime_data.event_store.add_pet(
        Pet(rfid_code="1", location="home", last_seen=None, label="Mittens")
    )
    entry.runtime_data.devices = [Device(device_id=DEVICE_ID, description="Door")]
    hass = MagicMock(data={})
    hass.async_add_executor_job = AsyncMock(side_effect=lambda job, *args: job(*args))
    hass.config_entries.async_loaded_entries.return_value = [entry]
    return hass, client.send_message, events


async def ask(hass: MagicMock, **msg: Any) -> dict[str, Any]:
    """Return the result of the command."""
    connection = MagicMock()
    msg = {"id": 1, "period": "year", "offset": 0, **msg}
    await websocket_outdoor.__wrapped__(hass, connection, msg)
    connection.send_error.assert_not_called()
    return connection.send_result.call_args.args[1]


@pytest.mark.asyncio
async def test_command_returns_the_cats() -> None:
    """The numbers of a cat are returned, and not loaded again."""
    hass, send_message, _ = make_hass(20)
    results = {period: await ask(hass, period=period) for period in PERIODS}
    send_message.reset_mock()
    assert (await ask(hass))["cats"][0]["trips"] == results["year"]["cats"][0]["trips"]
    send_message.assert_not_awaited()

    for result in results.values():
        assert result["pending"] == 0
        (cat,) = result["cats"]
        assert cat["name"] == "Mittens"
        assert cat["is_outside"] is False
        assert sum(bar["trips"] for bar in cat["bars"]) == cat["trips"]


@pytest.mark.asyncio
async def test_prey_and_human_activity_are_counted() -> None:
    """Corrections count, and what belongs to no cat is reported separately."""
    hass, _, events = make_hass(20)
    events[4].update(eventClassification=3, rfidCodes=["1"])
    events[8].update(
        eventClassification=1, eventManualClassification=3, rfidCodes=["1"]
    )
    events[12].update(
        eventClassification=3, eventManualClassification=1, rfidCodes=["1"]
    )
    events[16].update(eventClassification=3, rfidCodes=[])
    for number in (18, 19):
        events[number].update(eventClassification=4, rfidCodes=[])
    bounds = [datetime.now(UTC) - timedelta(days=2), datetime.now(UTC)]
    with patch("custom_components.onlycat.outdoor.period_bounds", return_value=bounds):
        result = await ask(hass)

    (cat,) = result["cats"]
    assert (cat["prey"], cat["prey_tries"]) == (2, 2)
    assert sum(bar["prey"] for bar in cat["bars"]) == cat["prey"]
    assert result["unassigned_prey"] == 1
    human = result["human"]
    assert (human["count"], human["events"]) == (2, 2)
    assert sum(bar["count"] for bar in human["bars"]) == human["count"]


@pytest.mark.asyncio
async def test_movement_without_a_chip_is_ignored() -> None:
    """Without a chip it may be a stranger, a hand or the wind."""
    hass, send_message, events = make_hass(4)
    reply = send_message.side_effect

    async def without_chip(request: str, data: dict, **kwargs: Any) -> Any:
        answer = await reply(request, data, **kwargs)
        if request == "getEventSummary" and data["eventId"] == events[3]["eventId"]:
            answer["subevents"][0]["rfidCode"] = None
        return answer

    send_message.side_effect = without_chip
    bounds = [datetime.now(UTC) - timedelta(days=2), datetime.now(UTC)]
    with patch("custom_components.onlycat.outdoor.period_bounds", return_value=bounds):
        (cat,) = (await ask(hass))["cats"]
    # Two entries in a row are left
    assert cat["estimated"] > 0


def restart(hass: MagicMock) -> None:
    """Replace the event store by one with the stored data."""
    data = hass.config_entries.async_loaded_entries.return_value[0].runtime_data
    old = data.event_store
    data.event_store = EventStore(old._api_client)  # noqa: SLF001
    for pet in old.get_pets():
        data.event_store.add_pet(pet)
    stored = json.loads(json.dumps(old.get_history(DEVICE_ID).dump()))
    data.event_store.get_history(DEVICE_ID).restore(stored)
    hass.data.clear()


async def run_background(hass: MagicMock) -> None:
    """Run the background task that was started last."""
    entry = hass.config_entries.async_loaded_entries.return_value[0]
    with patch("custom_components.onlycat.outdoor.BATCH_PAUSE", 0):
        await entry.async_create_background_task.call_args.args[1]


def fixed_period(days: float) -> Any:
    """Show the last days as one bar."""
    now = datetime.now(UTC)
    return patch(
        "custom_components.onlycat.outdoor.period_bounds",
        return_value=[now - timedelta(days=days), now],
    )


@pytest.mark.asyncio
async def test_known_events_are_not_requested_again() -> None:
    """After a restart only the newest page of events is loaded."""
    hass, send_message, _ = make_hass(20)
    with fixed_period(5):
        before = await ask(hass)
        restart(hass)
        send_message.reset_mock()
        after = await ask(hass)
    assert after["cats"][0]["trips"] == before["cats"][0]["trips"] > 0
    requests = [call.args[0] for call in send_message.await_args_list]
    assert requests == ["getDeviceEvents"]


@pytest.mark.asyncio
async def test_only_the_shown_period_is_loaded() -> None:
    """Summaries before the period and its lead time are not requested."""
    days, count = 40, 40 * 24
    hass, send_message, _ = make_hass(count)
    with fixed_period(1):
        pending = (await ask(hass))["pending"]
        needed = (1 + LEAD_TIME.days) * 24
        assert abs(pending - needed) <= len(["at", "each", "end"])
        await run_background(hass)
        result = await ask(hass)
    assert result["pending"] == 0
    assert result["has_older"]
    assert result["cats"][0]["estimated"] == 0
    requests = [call.args[0] for call in send_message.await_args_list]
    assert requests.count("getEventSummary") == pending

    with fixed_period(days + 1):
        assert (await ask(hass))["pending"] > 0
        await run_background(hass)
        result = await ask(hass)
    assert result["pending"] == 0
    assert not result["has_older"]
    assert result["cats"][0]["trips"] == count / 2
    assert result["cats"][0]["estimated"] == 0


@pytest.mark.asyncio
async def test_pages_beyond_the_first_ones_are_loaded() -> None:
    """A long period also needs events that the video card has not loaded."""
    count = MAX_HISTORY_PAGES * 50 + 130
    hass, _, _ = make_hass(count)
    with fixed_period(count / 24 + 1):
        await ask(hass)
        await run_background(hass)
        result = await ask(hass)
    assert (result["pending"], result["has_older"]) == (0, False)
    assert result["cats"][0]["trips"] == count / 2


@pytest.mark.asyncio
async def test_known_summary_behind_a_gap_makes_no_false_trip() -> None:
    """The video card may know single old events: they are not used alone."""
    hass, _, _ = make_hass(200)
    entry = hass.config_entries.async_loaded_entries.return_value[0]
    history = entry.runtime_data.event_store.get_history(DEVICE_ID)
    events = await history.async_events()
    await history.async_summaries([events[0], events[1], events[100], events[103]])
    with fixed_period(9):
        result = await ask(hass)
    entry.async_create_background_task.call_args.args[1].close()
    assert result["pending"] > 0
    (cat,) = result["cats"]
    assert (cat["trips"], cat["estimated"]) == (1, 0)


@pytest.mark.asyncio
async def test_known_numbers_stay_when_the_server_goes_offline() -> None:
    """The card is told that the rest cannot be loaded, and there is a pause."""
    hass, send_message, _ = make_hass(600)
    with fixed_period(1):
        await ask(hass)
        await run_background(hass)
        before = await ask(hass)
    send_message.side_effect = OnlyCatApiClientCommunicationError
    with fixed_period(24):
        assert not (await ask(hass))["is_offline"]
        await run_background(hass)
        send_message.reset_mock()
        result = await ask(hass)
    assert result["is_offline"]
    assert result["pending"] > 0
    assert result["cats"][0]["trips"] >= before["cats"][0]["trips"]
    send_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("is_starting", [True, False])
async def test_server_offline_without_known_events(*, is_starting: bool) -> None:
    """The card can tell this from other errors."""
    hass, send_message, _ = make_hass(5)
    send_message.side_effect = OnlyCatApiClientCommunicationError
    if is_starting:
        hass.config_entries.async_entries.return_value = [
            MagicMock(state=ConfigEntryState.SETUP_RETRY)
        ]
    connection = MagicMock()
    msg = {"id": 1, "period": "week", "offset": 0}
    await websocket_outdoor.__wrapped__(hass, connection, msg)
    assert connection.send_error.call_args.args[1] == "offline"
