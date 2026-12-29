"""
The events of a flap, from the newest back to where they were needed.

The newest events are loaded from the API when they are needed for the first
time, and older ones page by page when somebody looks at them. They are kept,
also after a restart, so each page is normally requested only once. The updates
pushed by OnlyCat keep them current.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from custom_components.onlycat.api import (
    OnlyCatApiClientCommunicationError,
    OnlyCatApiClientError,
)

from .event import Event
from .event_summary import EventSummary, SubEvent

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from custom_components.onlycat.api import OnlyCatApiClient

_LOGGER = logging.getLogger(__name__)

PAGE_SIZE = 50
# Pages that are loaded without being asked for: at the first use, and to look
# for missed events or corrections
MAX_HISTORY_PAGES = 20
MAX_STARRED_PAGES = 10
MAX_PARALLEL_SUMMARIES = 10
SUMMARY_TIMEOUT = 10
# Seconds until the newest events and the starred events are looked up again:
# stars and corrections made in the app are not pushed for older events
REFRESH_INTERVAL = 3600
# Seconds until MAX_HISTORY_PAGES are loaded again, as events can be corrected
RELOAD_INTERVAL = 24 * 3600
# Seconds until a failed refresh is repeated
RETRY_INTERVAL = 60
# A summary that is still missing or provisional after this time stays so
SUMMARY_SETTLED = timedelta(hours=1)


def newest_first(events: Iterable[Event]) -> list[Event]:
    """Sort events by time."""
    return sorted(
        events,
        key=lambda event: (
            event.timestamp or datetime.min.replace(tzinfo=UTC),
            event.event_id,
        ),
        reverse=True,
    )


def is_old(event: Event) -> bool:
    """Return whether the summary of an event is not expected to change."""
    # Only some very old events have no time
    return event.frame_count is not None and (
        event.timestamp is None or datetime.now(UTC) - event.timestamp > SUMMARY_SETTLED
    )


@dataclass
class _Page:
    """A page of the event list of the API."""

    events: dict[int, Event] = field(default_factory=dict)
    deleted: set[int] = field(default_factory=set)
    # The cursor for the next page, and the event it belongs to
    oldest_global_id: int | None = None
    oldest_event_id: int | None = None

    def is_last(self, before: int | None) -> bool:
        """Return whether there is nothing older than this page."""
        return self.oldest_global_id is None or (
            before is not None and self.oldest_global_id >= before
        )


def _pack_event(event: Event) -> list[Any]:
    """Return the parts of an event that are stored, without its access token."""
    return [
        event.event_id,
        event.global_id,
        event.timestamp.isoformat() if event.timestamp else None,
        event.frame_count,
        event.event_trigger_source and event.event_trigger_source.value,
        event.event_classification and event.event_classification.value,
        event.event_manual_classification and event.event_manual_classification.value,
        event.poster_frame_index,
        event.rfid_codes,
    ]


def _unpack_event(device_id: str, values: list[Any]) -> Event:
    """Return a stored event."""
    keys = (
        "eventId",
        "globalId",
        "timestamp",
        "frameCount",
        "eventTriggerSource",
        "eventClassification",
        "eventManualClassification",
        "posterFrameIndex",
        "rfidCodes",
    )
    return Event.from_api_response(
        {"deviceId": device_id, **dict(zip(keys, values, strict=True))}
    )


def _pack_summary(summary: EventSummary | None) -> list[Any] | None:
    """Return the parts of a summary that are stored."""
    if summary is None:
        return None
    return [
        summary.processed_frame_count,
        [[str(s.action), str(s.direction), s.rfid_code] for s in summary.subevents],
    ]


def _unpack_summary(
    device_id: str, event_id: int, values: list[Any] | None
) -> EventSummary | None:
    """Return a stored summary."""
    if values is None:
        return None
    frame_count, subevents = values
    return EventSummary(
        device_id=device_id,
        event_id=event_id,
        processed_frame_count=frame_count,
        subevents=[
            SubEvent.from_api_response(
                {"action": action, "direction": direction, "rfidCode": rfid_code}
            )
            for action, direction, rfid_code in subevents
        ],
    )


class EventHistory:
    """The events of a flap without gaps, with their summaries and stars."""

    def __init__(
        self,
        api_client: OnlyCatApiClient,
        device_id: str,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        """Initialize an empty history."""
        self._api_client = api_client
        self._device_id = device_id
        self._on_change = on_change
        self._events: dict[int, Event] = {}
        self._sorted: list[Event] | None = None
        # The global ID of the oldest event, and whether there are no older ones
        self._cursor: int | None = None
        self._is_complete = False
        self._summaries: dict[int, EventSummary | None] = {}
        # Events whose summary was looked up late enough to stay as it is
        self._settled: set[int] = set()
        self._starred: dict[int, Event] = {}
        # Whether the stars were ever looked up successfully
        self.knows_starred = False
        self._lock = asyncio.Lock()
        self._starred_lock = asyncio.Lock()
        self._summaries_lock = asyncio.Lock()
        # Events pushed while the list is loading, which may be older than them
        self._pushed: set[int] = set()
        # Pushed events not found in the list yet: others may be missing before
        self._unlisted: set[int] = set()
        self._loaded_at: float | None = None
        self._loaded_time: datetime | None = None
        self._refresh_at: float = 0
        self._starred_refresh_at: float = 0

    def dump(self) -> dict[str, Any]:
        """
        Return the data to store.

        This runs in another thread, so it works on copies.
        """
        unlisted = set(self._unlisted)
        events = [e for e in list(self._events.values()) if e.event_id not in unlisted]
        settled = set(self._settled)
        summaries = dict(self._summaries)
        return {
            "cursor": self._cursor,
            "is_complete": self._is_complete,
            "loaded": self._loaded_time.isoformat() if self._loaded_time else None,
            "events": [_pack_event(event) for event in events],
            "summaries": [
                [event.event_id, _pack_summary(summaries[event.event_id])]
                for event in events
                if event.event_id in summaries
                and (
                    event.event_id in settled
                    or (
                        (summary := summaries[event.event_id]) is not None
                        and summary.is_final_for(event)
                    )
                )
            ],
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Use stored data."""
        events = [_unpack_event(self._device_id, values) for values in data["events"]]
        self._events = {event.event_id: event for event in events}
        self._sorted = None
        self._summaries = {
            event_id: _unpack_summary(self._device_id, event_id, values)
            for event_id, values in data["summaries"]
        }
        self._settled = set(self._summaries)
        self._cursor = data["cursor"]
        self._is_complete = data["is_complete"]
        if data["loaded"]:
            self._loaded_time = datetime.fromisoformat(data["loaded"])
            age = (datetime.now(UTC) - self._loaded_time).total_seconds()
            self._loaded_at = time.monotonic() - max(age, 0)

    def _changed(self) -> None:
        """Note a change that has to be stored."""
        self._sorted = None
        if self._on_change is not None:
            self._on_change()

    @property
    def has_older(self) -> bool:
        """Return whether OnlyCat may have older events than the known ones."""
        return not self._is_complete

    def mark_stale(self) -> None:
        """Look for missed events at the next use, after a lost connection."""
        self._refresh_at = 0
        self._starred_refresh_at = 0
        self._summaries = {
            event_id: summary
            for event_id, summary in self._summaries.items()
            if event_id in self._settled
            or (
                summary is not None and summary.is_final_for(self._events.get(event_id))
            )
        }

    def add_event(self, event: Event) -> None:
        """Add or update an event that was pushed by OnlyCat."""
        if event.event_id is None:
            return
        if (known := self._events.get(event.event_id)) is not None:
            known.update_from(event)
        elif (
            event.global_id is not None
            and self._cursor is not None
            and event.global_id < self._cursor
        ):
            # It is loaded together with its neighbours, when they are needed
            return
        elif event.timestamp is not None:
            self._events[event.event_id] = replace(event)
            self._unlisted.add(event.event_id)
        else:
            # Only a part of an unknown event: look it up at the next use
            self._refresh_at = 0
            return
        self._pushed.add(event.event_id)
        self._changed()

    def add_summary(self, summary: EventSummary) -> None:
        """Add a summary that was pushed by OnlyCat."""
        if (known := self._summaries.get(summary.event_id)) is not None:
            known.update_from(summary)
        else:
            self._summaries[summary.event_id] = replace(summary)
        self._changed()

    async def async_recent_events(self) -> list[Event]:
        """Return at least the newest page of events, without loading more."""
        if self._loaded_at is not None:
            return await self.async_events()
        page = await self._async_request_page(
            "getDeviceEvents", {"deviceId": self._device_id}
        )
        return newest_first(page.events.values())

    async def async_events(self) -> list[Event]:
        """
        Return the events known so far, newest first.

        The first use loads the newest MAX_HISTORY_PAGES. Known events are
        returned if they cannot be refreshed.
        """
        async with self._lock:
            now = time.monotonic()
            if self._loaded_at is None:
                await self._async_load_newest(now)
            reload = now - self._loaded_at > RELOAD_INTERVAL
            if reload or now >= self._refresh_at:
                # Losing the connection in the meantime sets this to 0 again
                self._refresh_at = now + REFRESH_INTERVAL
                try:
                    await self._async_refresh(reload=reload)
                except OnlyCatApiClientError as err:
                    _LOGGER.debug("Cannot refresh the OnlyCat events: %s", err)
                    self._refresh_at = now + RETRY_INTERVAL
                    if reload:
                        self._loaded_at = now - RELOAD_INTERVAL + RETRY_INTERVAL
                else:
                    if reload:
                        self._set_loaded(now)
            if self._sorted is None:
                self._sorted = newest_first(self._events.values())
            return list(self._sorted)

    async def async_load_older(self) -> None:
        """Load the page of events before the oldest known one."""
        async with self._lock:
            if self.has_older:
                await self._async_load_page()

    def _set_loaded(self, now: float) -> None:
        """Note that the newest pages were loaded."""
        self._loaded_at = now
        self._loaded_time = datetime.now(UTC)
        self._changed()

    async def _async_load_newest(self, now: float) -> None:
        """Load the first pages. After a failure this goes on where it stopped."""
        if self._cursor is None:
            self._refresh_at = now + REFRESH_INTERVAL
        for _ in range(MAX_HISTORY_PAGES):
            if self._is_complete or len(self._events) >= MAX_HISTORY_PAGES * PAGE_SIZE:
                break
            await self._async_load_page()
        self._set_loaded(now)

    async def _async_load_page(self) -> None:
        """Load the next older page, or the newest one at first."""
        self._pushed.clear()
        criteria: dict[str, Any] = {"deviceId": self._device_id}
        if self._cursor is not None:
            criteria["beforeGlobalId"] = self._cursor
        page = await self._async_request_page("getDeviceEvents", criteria)
        # What was pushed in the meantime is newer than the list
        self._events |= {
            event_id: event
            for event_id, event in page.events.items()
            if event_id not in self._pushed
        }
        for event_id in page.deleted:
            self._events.pop(event_id, None)
        self._unlisted -= page.events.keys() | page.deleted
        if page.is_last(self._cursor):
            self._is_complete = True
        else:
            self._cursor = page.oldest_global_id
        self._changed()

    async def _async_refresh(self, *, reload: bool) -> None:
        """Load the newest pages again, normally only up to a known event."""
        self._pushed.clear()
        known = self._events.keys() - self._unlisted
        loaded: dict[int, Event] = {}
        deleted: set[int] = set()
        cursor: int | None = None
        is_last = False
        for _ in range(MAX_HISTORY_PAGES):
            criteria: dict[str, Any] = {"deviceId": self._device_id}
            if cursor is not None:
                criteria["beforeGlobalId"] = cursor
            page = await self._async_request_page("getDeviceEvents", criteria)
            loaded |= page.events
            deleted |= page.deleted
            if is_last := page.is_last(cursor):
                break
            cursor = page.oldest_global_id
            if not reload and page.oldest_event_id in known:
                break
        pushed = {
            event_id: self._events[event_id]
            for event_id in self._pushed
            if event_id in self._events
        }
        if is_last:
            events = loaded
            self._is_complete = True
            self._cursor = cursor
        elif not known & (loaded.keys() | deleted):
            # Too much was missed: the known events are loaded again when needed
            events = loaded
            self._is_complete = False
            self._cursor = cursor
        else:
            # An event that is missing in the loaded part no longer exists
            events = {
                event_id: event
                for event_id, event in self._events.items()
                if event.global_id is not None and event.global_id < cursor
            } | loaded
            self._cursor = min(cursor, self._cursor or cursor)
        for event_id in deleted:
            events.pop(event_id, None)
        self._events = events | pushed
        self._unlisted &= pushed.keys()
        self._summaries = {
            event_id: summary
            for event_id, summary in self._summaries.items()
            if event_id in self._events or event_id in self._starred
        }
        self._settled &= self._summaries.keys()
        self._changed()

    def with_starred(self, events: list[Event]) -> list[Event]:
        """Return events together with the starred ones, which may be older."""
        known = {event.event_id for event in events}
        missing = [e for e in self._starred.values() if e.event_id not in known]
        return newest_first([*events, *missing]) if missing else events

    async def async_starred(self) -> set[int]:
        """Return the IDs of the events that are starred in the OnlyCat app."""
        async with self._starred_lock:
            now = time.monotonic()
            if now < self._starred_refresh_at:
                return set(self._starred)
            # Losing the connection in the meantime sets this to 0 again
            self._starred_refresh_at = now + REFRESH_INTERVAL
            starred: dict[int, Event] = {}
            # Only getEvents supports this criterion, getDeviceEvents ignores it
            criteria: dict[str, Any] = {"isStarred": True}
            try:
                for _ in range(MAX_STARRED_PAGES):
                    page = await self._async_request_page("getEvents", criteria)
                    starred |= page.events
                    if (
                        page.oldest_global_id is None
                        or page.oldest_global_id == criteria.get("beforeGlobalId")
                    ):
                        break
                    criteria["beforeGlobalId"] = page.oldest_global_id
            except OnlyCatApiClientError as err:
                _LOGGER.debug("Cannot get the starred events: %s", err)
                self._starred_refresh_at = now + RETRY_INTERVAL
                return set(self._starred)
            self._starred = starred
            self.knows_starred = True
            return set(starred)

    async def async_summaries(self, events: list[Event]) -> dict[int, EventSummary]:
        """
        Return the summaries of events.

        An event whose summary cannot be loaded is left out.
        """
        if all(event.event_id in self._summaries for event in events):
            return self.known_summaries(events)
        # A second caller waits, and then only loads what is still missing
        async with self._summaries_lock:
            missing = [
                event for event in events if event.event_id not in self._summaries
            ]
            loaded = await self._async_load_summaries(missing)
        return loaded | self.known_summaries(events)

    def known_summaries(self, events: list[Event]) -> dict[int, EventSummary]:
        """Return the summaries of events that are known without a request."""
        return {
            event.event_id: summary
            for event in events
            if (summary := self._summaries.get(event.event_id)) is not None
        }

    async def _async_load_summaries(
        self, events: list[Event]
    ) -> dict[int, EventSummary]:
        """Request the summaries of events, a few at a time."""
        result: dict[int, EventSummary] = {}
        semaphore = asyncio.Semaphore(MAX_PARALLEL_SUMMARIES)

        async def load(event: Event) -> None:
            """Load the summary of one event."""
            async with semaphore:
                summary = await self._async_request_summary(event)
            if summary is not None:
                result[event.event_id] = summary

        try:
            async with asyncio.timeout(SUMMARY_TIMEOUT):
                replies = await asyncio.gather(
                    *(load(event) for event in events), return_exceptions=True
                )
        except TimeoutError:
            _LOGGER.debug("Timeout loading event summaries")
            return result
        for reply in replies:
            if isinstance(reply, OnlyCatApiClientError):
                _LOGGER.debug("Cannot get an OnlyCat event summary: %s", reply)
            elif isinstance(reply, BaseException):
                raise reply
        return result

    def settled_summary(self, event: Event) -> tuple[bool, EventSummary | None]:
        """Return whether the summary of an event is known and stays so, and it."""
        if event.event_id not in self._summaries:
            return False, None
        summary = self._summaries[event.event_id]
        is_settled = is_old(event) or (
            summary is not None and summary.is_final_for(event)
        )
        return is_settled, summary

    async def _async_request_summary(self, event: Event) -> EventSummary | None:
        """Load a summary, and keep it unless it can still change."""
        reply = await self._api_client.send_message(
            "getEventSummary",
            {
                "deviceId": self._device_id,
                "eventId": event.event_id,
                "subscribe": False,
            },
            notify_listeners=False,
        )
        # A summary that was pushed in the meantime is newer
        if (pushed := self._summaries.get(event.event_id)) is not None:
            return pushed
        summary = (
            EventSummary.from_api_response(reply) if isinstance(reply, dict) else None
        )
        if is_old(event) or (summary is not None and summary.is_final_for(event)):
            self._summaries[event.event_id] = summary
            self._settled.add(event.event_id)
            self._changed()
        return summary

    async def _async_request_page(
        self, request: str, criteria: dict[str, Any]
    ) -> _Page:
        """Return one page of events of the flap."""
        reply = await self._api_client.send_message(
            request, {**criteria, "subscribe": False}, notify_listeners=False
        )
        if not isinstance(reply, list):
            msg = f"Unexpected {request} response: {reply}"
            raise OnlyCatApiClientCommunicationError(msg)
        page = _Page()
        for raw in reply:
            if not isinstance(raw, dict):
                continue
            global_id = raw.get("globalId")
            if global_id and (
                page.oldest_global_id is None or global_id < page.oldest_global_id
            ):
                page.oldest_global_id = global_id
                page.oldest_event_id = raw.get("eventId")
            if raw.get("deviceId") not in (None, self._device_id):
                continue
            if raw.get("deletedAt"):
                page.deleted.add(raw.get("eventId"))
                continue
            event = Event.from_api_response(raw)
            if event is not None and event.event_id is not None:
                page.events[event.event_id] = event
        return page
