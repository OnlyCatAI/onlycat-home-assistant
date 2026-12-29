"""
The events of a flap, kept in memory.

The events are loaded from the API once, when they are needed for the first
time. After that the updates pushed by OnlyCat keep them current, so showing
them again needs no API requests.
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
from .event_summary import EventSummary

if TYPE_CHECKING:
    from collections.abc import Iterable

    from custom_components.onlycat.api import OnlyCatApiClient

_LOGGER = logging.getLogger(__name__)

MAX_HISTORY_PAGES = 400
MAX_STARRED_PAGES = 10
MAX_PARALLEL_SUMMARIES = 10
SUMMARY_TIMEOUT = 10
# Seconds until the newest events and the starred events are looked up again:
# stars and corrections made in the app are not pushed for older events
REFRESH_INTERVAL = 3600
# Seconds until all events are loaded again, as old ones can be corrected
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


@dataclass
class _Page:
    """A page of the event list of the API."""

    events: dict[int, Event] = field(default_factory=dict)
    deleted: set[int] = field(default_factory=set)
    # The cursor for the next page, and the event it belongs to
    oldest_global_id: int | None = None
    oldest_event_id: int | None = None


class EventHistory:
    """All events of a flap, with their summaries and stars."""

    def __init__(self, api_client: OnlyCatApiClient, device_id: str) -> None:
        """Initialize an empty history."""
        self._api_client = api_client
        self._device_id = device_id
        self._events: dict[int, Event] = {}
        self._summaries: dict[int, EventSummary | None] = {}
        self._starred: set[int] = set()
        self._lock = asyncio.Lock()
        self._starred_lock = asyncio.Lock()
        # Events pushed while the list is loading, which may be older than them
        self._pushed: set[int] = set()
        self._loaded_at: float | None = None
        self._refresh_at: float = 0
        self._starred_refresh_at: float = 0
        self._stale_count = 0

    def mark_stale(self) -> None:
        """Look for missed events at the next use, after a lost connection."""
        self._stale_count += 1
        self._refresh_at = 0
        self._starred_refresh_at = 0
        self._summaries = {
            event_id: summary
            for event_id, summary in self._summaries.items()
            if summary is not None and summary.is_final_for(self._events.get(event_id))
        }

    def add_event(self, event: Event) -> None:
        """Add or update an event that was pushed by OnlyCat."""
        if event.event_id is None:
            return
        if (known := self._events.get(event.event_id)) is not None:
            known.update_from(event)
        elif event.timestamp is not None:
            self._events[event.event_id] = replace(event)
        else:
            # Only a part of an unknown event: look it up at the next use
            self._stale_count += 1
            self._refresh_at = 0
            return
        self._pushed.add(event.event_id)

    def add_summary(self, summary: EventSummary) -> None:
        """Add a summary that was pushed by OnlyCat."""
        if (known := self._summaries.get(summary.event_id)) is not None:
            known.update_from(summary)
        else:
            self._summaries[summary.event_id] = replace(summary)

    async def async_recent_events(self) -> list[Event]:
        """Return at least the newest page of events, without loading all."""
        if self._loaded_at is not None:
            return await self.async_events()
        page = await self._async_request_page(
            "getDeviceEvents", {"deviceId": self._device_id}
        )
        return newest_first(page.events.values())

    async def async_events(self) -> list[Event]:
        """
        Return all events, newest first.

        Known events are returned if they cannot be refreshed.
        """
        async with self._lock:
            now = time.monotonic()
            reload = self._loaded_at is None or now - self._loaded_at > RELOAD_INTERVAL
            if reload or now >= self._refresh_at:
                stale_count = self._stale_count
                try:
                    await self._async_load(reload=reload)
                except OnlyCatApiClientError as err:
                    if self._loaded_at is None:
                        raise
                    _LOGGER.debug("Cannot refresh the OnlyCat events: %s", err)
                    self._refresh_at = now + RETRY_INTERVAL
                    if reload:
                        self._loaded_at = now - RELOAD_INTERVAL + RETRY_INTERVAL
                else:
                    if stale_count == self._stale_count:
                        self._refresh_at = now + REFRESH_INTERVAL
                    if reload:
                        self._loaded_at = now
            return newest_first(self._events.values())

    async def _async_load(self, *, reload: bool) -> None:
        """Load the event list, up to the first page that ends with a known event."""
        self._pushed.clear()
        known = set() if reload else set(self._events)
        loaded: dict[int, Event] = {}
        deleted: set[int] = set()
        criteria: dict[str, Any] = {"deviceId": self._device_id}
        for _ in range(MAX_HISTORY_PAGES):
            page = await self._async_request_page("getDeviceEvents", criteria)
            is_new = bool(page.events.keys() - loaded.keys()) or bool(
                page.deleted - deleted
            )
            loaded |= page.events
            deleted |= page.deleted
            if (
                not is_new
                or page.oldest_global_id is None
                or page.oldest_event_id in known
            ):
                break
            criteria["beforeGlobalId"] = page.oldest_global_id
        # What was pushed in the meantime is newer than the list
        pushed = {
            event_id: self._events[event_id]
            for event_id in self._pushed
            if event_id in self._events
        }
        events = loaded if reload else self._events | loaded
        for event_id in deleted:
            events.pop(event_id, None)
        self._events = events | pushed
        if reload:
            self._summaries = {
                event_id: summary
                for event_id, summary in self._summaries.items()
                if event_id in self._events and summary is not None
            }

    async def async_starred(self) -> set[int]:
        """Return the IDs of the events that are starred in the OnlyCat app."""
        async with self._starred_lock:
            now = time.monotonic()
            if now < self._starred_refresh_at:
                return self._starred
            stale_count = self._stale_count
            starred: set[int] = set()
            # Only getEvents supports this criterion, getDeviceEvents ignores it
            criteria: dict[str, Any] = {"isStarred": True}
            try:
                for _ in range(MAX_STARRED_PAGES):
                    page = await self._async_request_page("getEvents", criteria)
                    starred |= page.events.keys()
                    if (
                        page.oldest_global_id is None
                        or page.oldest_global_id == criteria.get("beforeGlobalId")
                    ):
                        break
                    criteria["beforeGlobalId"] = page.oldest_global_id
            except OnlyCatApiClientError as err:
                _LOGGER.debug("Cannot get the starred events: %s", err)
                self._starred_refresh_at = now + RETRY_INTERVAL
                return self._starred
            self._starred = starred
            if stale_count == self._stale_count:
                self._starred_refresh_at = now + REFRESH_INTERVAL
            return self._starred

    async def async_summaries(self, events: list[Event]) -> dict[int, EventSummary]:
        """
        Return the summaries of events.

        An event whose summary cannot be loaded is left out.
        """
        result: dict[int, EventSummary] = {}
        missing: list[Event] = []
        for event in events:
            if event.event_id not in self._summaries:
                missing.append(event)
            elif (summary := self._summaries[event.event_id]) is not None:
                result[event.event_id] = summary
        if not missing:
            return result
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
                    *(load(event) for event in missing), return_exceptions=True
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
        # Only some very old events have no time
        settled = event.frame_count is not None and (
            event.timestamp is None
            or datetime.now(UTC) - event.timestamp > SUMMARY_SETTLED
        )
        if settled or (summary is not None and summary.is_final_for(event)):
            self._summaries[event.event_id] = summary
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
