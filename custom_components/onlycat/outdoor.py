"""Statistics of the time the cats spend outside."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.util import dt as dt_util

from .api import OnlyCatApiClientError
from .const import DOMAIN
from .data.event import EventClassification
from .data.event_history import is_old
from .data.outdoor import Sighting, build_timelines, count_periods, group_occasions
from .media_source import ERR_OFFLINE, waits_for_server

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data.__init__ import OnlyCatConfigEntry
    from .data.event import Event
    from .data.event_history import EventHistory
    from .data.outdoor import Occasion, Timeline

_LOGGER = logging.getLogger(__name__)

DATA_LOADERS = f"{DOMAIN}_outdoor_loaders"
DATA_REGISTERED = f"{DOMAIN}_outdoor_registered"
PERIODS = ("day", "week", "month", "year")
SECONDS_PER_DAY = 86400
# Missing summaries are loaded gently
BATCH_SIZE = 40
BATCH_PAUSE = 0.5
RETRY_INTERVAL = 60
# Time before a period that is loaded, too: the estimates learn from it
LEAD_TIME = timedelta(days=14)
BEGINNING = datetime.min.replace(tzinfo=UTC)


def _is_missing(history: EventHistory, event: Event) -> bool:
    """
    Return whether the summary of an event still has to be loaded.

    The one of a new event is not awaited, as OnlyCat pushes it soon.
    """
    return is_old(event) and not history.settled_summary(event)[0]


class _Loader:
    """
    Loads what the statistics of a config entry need.

    That is every event since some time, with its summary. The event store keeps
    them, so each is requested only once, also after a restart.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the loader."""
        self._hass = hass
        self._since = BEGINNING
        self._task: asyncio.Task[None] | None = None
        self._retry_at: float = 0

    @property
    def _is_loading(self) -> bool:
        """Return whether events are being loaded."""
        return self._task is not None and not self._task.done()

    @property
    def is_offline(self) -> bool:
        """Return whether loading has failed and waits for the next try."""
        return not self._is_loading and time.monotonic() < self._retry_at

    async def async_load(self, entry: OnlyCatConfigEntry, since: datetime) -> int:
        """
        Load the events since a time, many of them in the background.

        Returns how many are missing.
        """
        self._since = min(self._since, since) if self._is_loading else since
        if self._is_loading or time.monotonic() < self._retry_at:
            return await self._async_count_missing(entry)
        for device in entry.runtime_data.devices:
            history = entry.runtime_data.event_store.get_history(device.device_id)
            unknown = [
                event
                for event in await self._async_events(history)
                if history.settled_summary(event)[1] is None
                and not history.settled_summary(event)[0]
            ]
            if len(unknown) <= BATCH_SIZE:
                await history.async_summaries(unknown)
        if missing := await self._async_count_missing(entry):
            self._task = entry.async_create_background_task(
                self._hass, self._async_load(entry), f"{DOMAIN}_outdoor"
            )
        return missing

    async def _async_events(self, history: EventHistory) -> list[Event]:
        """Return the known events that are needed, newest first."""
        return [
            event
            for event in await history.async_events()
            if event.timestamp
            and event.timestamp >= self._since
            and event.frame_count is not None
        ]

    async def _async_needs_page(self, history: EventHistory) -> bool:
        """Return whether older events are needed than the known ones."""
        if not history.has_older:
            return False
        times = [e.timestamp for e in await history.async_events() if e.timestamp]
        return not times or times[-1] >= self._since

    async def _async_count_missing(self, entry: OnlyCatConfigEntry) -> int:
        """Return how many events are missing, at least 1 if this is not known."""
        count = 0
        needs_page = False
        for device in entry.runtime_data.devices:
            history = entry.runtime_data.event_store.get_history(device.device_id)
            events = await self._async_events(history)
            count += sum(_is_missing(history, event) for event in events)
            needs_page |= await self._async_needs_page(history)
        return max(count, int(needs_page))

    async def _async_load(self, entry: OnlyCatConfigEntry) -> None:
        """Load what is missing, the newest first."""
        try:
            for device in entry.runtime_data.devices:
                history = entry.runtime_data.event_store.get_history(device.device_id)
                while await self._async_load_part(history):
                    pass
        except OnlyCatApiClientError as err:
            _LOGGER.debug("Cannot load the OnlyCat events: %s", err)
            self._retry_at = time.monotonic() + RETRY_INTERVAL

    async def _async_load_part(self, history: EventHistory) -> bool:
        """Load some summaries or a page of events. Return False at the end."""
        events = await self._async_events(history)
        missing = [event for event in events if _is_missing(history, event)]
        if missing:
            batch = missing[:BATCH_SIZE]
            await history.async_summaries(batch)
            if all(_is_missing(history, event) for event in batch):
                msg = "No summary could be loaded"
                raise OnlyCatApiClientError(msg)
        elif await self._async_needs_page(history):
            await history.async_load_older()
        else:
            return False
        await asyncio.sleep(BATCH_PAUSE)
        return True


async def _async_known_since(entry: OnlyCatConfigEntry) -> datetime:
    """
    Return since when everything that the flaps have seen is known.

    A missing event before would look like a way that the flap has not seen.
    """
    since = BEGINNING
    for device in entry.runtime_data.devices:
        history = entry.runtime_data.event_store.get_history(device.device_id)
        events = [e for e in await history.async_events() if e.timestamp]
        gap = next((e.timestamp for e in events if _is_missing(history, e)), None)
        if gap is not None:
            since = max(since, gap + timedelta(microseconds=1))
        elif history.has_older and events:
            since = max(since, events[-1].timestamp)
    return since


async def _async_sightings(
    entry: OnlyCatConfigEntry, since: datetime
) -> list[Sighting]:
    """Return the cats that were seen since a time."""
    sightings: list[Sighting] = []
    for device in entry.runtime_data.devices:
        history = entry.runtime_data.event_store.get_history(device.device_id)
        for event in await history.async_events():
            if event.timestamp is None or event.timestamp < since:
                continue
            _, summary = history.settled_summary(event)
            sightings.extend(
                sighting
                for subevent in (summary.subevents if summary else [])
                # Without a chip it can be a stranger, a hand or the wind
                if subevent.rfid_code
                and (
                    sighting := Sighting.from_subevent(
                        event.timestamp,
                        subevent.action,
                        subevent.direction,
                        subevent.rfid_code,
                    )
                )
            )
    return sightings


async def _async_times(
    entry: OnlyCatConfigEntry, classification: EventClassification, since: datetime
) -> dict[str | None, list[datetime]]:
    """Return the times of events since a time by chip, None if none was read."""
    times: dict[str | None, list[datetime]] = defaultdict(list)
    for device in entry.runtime_data.devices:
        history = entry.runtime_data.event_store.get_history(device.device_id)
        for event in await history.async_events():
            if (
                event.timestamp
                and event.timestamp >= since
                and event.effective_classification == classification
            ):
                for rfid_code in set(event.rfid_codes or [None]):
                    times[rfid_code].append(event.timestamp)
    return times


def _month_start(year: int, month: int) -> datetime:
    """Return the local start of a month, which may be out of the year."""
    years, month_index = divmod(month - 1, 12)
    return dt_util.start_of_local_day(
        datetime(year + years, month_index + 1, 1, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    )


def period_bounds(period: str, offset: int, now: datetime) -> list[datetime]:
    """Return the bounds of the bars: hours, days or months in local time."""
    today = dt_util.start_of_local_day(now)
    if period == "year":
        year = today.year + offset
        return [_month_start(year, month) for month in range(1, 14)]
    if period == "month":
        first = _month_start(today.year, today.month + offset)
        end = _month_start(today.year, today.month + offset + 1)
        days = (end.date() - first.date()).days
    elif period == "week":
        monday = today.date() + timedelta(days=7 * offset - today.weekday())
        first = dt_util.start_of_local_day(monday)
        days = 7
    else:
        first = dt_util.start_of_local_day(today.date() + timedelta(days=offset))
        end = dt_util.start_of_local_day(first.date() + timedelta(days=1))
        start = dt_util.as_utc(first)
        hours = round((dt_util.as_utc(end) - start) / timedelta(hours=1))
        return [
            dt_util.as_local(start + timedelta(hours=hour)) for hour in range(hours + 1)
        ]
    return [
        dt_util.start_of_local_day(first.date() + timedelta(days=day))
        for day in range(days + 1)
    ]


def summarize(
    timeline: Timeline, catches: list[Occasion], bounds: list[datetime], now: datetime
) -> dict[str, Any]:
    """Return the numbers of a cat for a period, times in seconds."""
    bars = count_periods(timeline, bounds, now)
    outside = sum(bar.outside for bar in bars)
    covered = sum(bar.covered for bar in bars)
    trips = sum(bar.trips for bar in bars)
    lengths = [
        (trip.end - trip.start).total_seconds()
        for trip in timeline.trips
        if trip.end is not None and bounds[0] <= trip.start < bounds[-1]
    ]
    days = covered / SECONDS_PER_DAY
    caught = [catch for catch in catches if bounds[0] <= catch.time < bounds[-1]]
    return {
        "is_outside": timeline.is_outside,
        "since": timeline.since.isoformat() if timeline.since else None,
        "outside": round(outside),
        "estimated": round(sum(bar.estimated for bar in bars)),
        "trips": trips,
        # An average of less than one day would be an extrapolation
        "outside_per_day": round(outside / days) if days >= 1 else None,
        "trips_per_day": round(trips / days, 1) if days >= 1 else None,
        "average_trip": round(sum(lengths) / len(lengths)) if lengths else None,
        "longest_trip": round(max(lengths)) if lengths else None,
        "prey": len(caught),
        "prey_tries": sum(catch.events for catch in caught),
        "bars": [
            {
                "start": bar.start.isoformat(),
                "outside": round(bar.outside),
                "estimated": round(bar.estimated),
                "covered": round(bar.covered),
                "trips": bar.trips,
                "prey": sum(bar.start <= catch.time < end for catch in caught),
            }
            for bar, end in zip(bars, bounds[1:], strict=True)
        ],
    }


def summarize_occasions(
    occasions: list[Occasion], bounds: list[datetime]
) -> dict[str, Any]:
    """Return how often something happened in a period."""
    current = [item for item in occasions if bounds[0] <= item.time < bounds[-1]]
    return {
        "count": len(current),
        "events": sum(item.events for item in current),
        "bars": [
            {
                "start": start.isoformat(),
                "count": sum(start <= item.time < end for item in current),
            }
            for start, end in pairwise(bounds)
        ],
    }


def async_register_outdoor(hass: HomeAssistant) -> None:
    """Register the command, once for all config entries."""
    if hass.data.get(DATA_REGISTERED):
        return
    websocket_api.async_register_command(hass, websocket_outdoor)
    hass.data[DATA_REGISTERED] = True


@websocket_api.websocket_command(
    {
        vol.Required("type"): "onlycat/outdoor",
        vol.Optional("period", default="week"): vol.In(PERIODS),
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=-3660, max=0)),
    }
)
@websocket_api.async_response
async def websocket_outdoor(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """
    Return how long the cats with a name in the OnlyCat app were outside.

    An offset of -1 is the period before the current one. While "pending" is not
    zero, about so many events of the period are still being loaded, and the
    numbers only cover the time after them.
    """
    now = dt_util.now()
    bounds = period_bounds(msg["period"], msg["offset"], now)
    since = bounds[0] - LEAD_TIME
    loaders: dict[str, _Loader] = hass.data.setdefault(DATA_LOADERS, {})
    if waits_for_server(hass):
        connection.send_error(msg["id"], ERR_OFFLINE, "OnlyCat is offline")
        return
    sightings: list[Sighting] = []
    prey: dict[str | None, list[datetime]] = defaultdict(list)
    human: set[datetime] = set()
    names: dict[str, str] = {}
    pending = 0
    is_offline = False
    has_older = False
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        loader = loaders.setdefault(entry.entry_id, _Loader(hass))
        try:
            pending += await loader.async_load(entry, since)
            known = await _async_known_since(entry)
            found = await _async_sightings(entry, known)
            caught = await _async_times(entry, EventClassification.CONTRABAND, known)
            handled = await _async_times(
                entry, EventClassification.HUMAN_ACTIVITY, known
            )
        except OnlyCatApiClientError as err:
            connection.send_error(
                msg["id"],
                ERR_OFFLINE,
                f"Cannot get the OnlyCat events: {err}",
            )
            return
        sightings.extend(found)
        for rfid_code, times in caught.items():
            prey[rfid_code].extend(times)
        human.update(*handled.values())
        is_offline |= loader.is_offline
        has_older |= known > BEGINNING
        names |= {
            pet.rfid_code: pet.label
            for pet in entry.runtime_data.event_store.get_pets()
            if pet.label and pet.label != pet.rfid_code
        }
    # This takes a while after some years
    found_timelines = await hass.async_add_executor_job(build_timelines, sightings, now)
    timelines = {
        rfid_code: timeline
        for rfid_code, timeline in found_timelines.items()
        if rfid_code in names
    }
    connection.send_result(
        msg["id"],
        {
            "start": bounds[0].isoformat(),
            "end": bounds[-1].isoformat(),
            "first": min(
                (timeline.first for timeline in timelines.values()), default=now
            ).isoformat(),
            # There can be data before "first", which is loaded when it is needed
            "has_older": has_older,
            "pending": pending,
            "is_offline": is_offline,
            # Events with prey for which no chip was read
            "unassigned_prey": summarize_occasions(
                group_occasions(prey.get(None, [])), bounds
            )["count"],
            "human": summarize_occasions(group_occasions(human), bounds),
            "cats": [
                {
                    "id": rfid_code,
                    "name": names[rfid_code],
                    **summarize(
                        timelines[rfid_code],
                        group_occasions(prey.get(rfid_code, [])),
                        bounds,
                        now,
                    ),
                }
                for rfid_code in sorted(timelines, key=lambda code: names[code])
            ],
        },
    )
