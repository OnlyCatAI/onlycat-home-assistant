"""Custom types for onlycat representing a pet."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from homeassistant.const import STATE_HOME, STATE_NOT_HOME

from .const import (
    ONLYCAT_LOCATION_INSIDE,
    ONLYCAT_LOCATION_OUTSIDE,
    ONLYCAT_LOCATION_SOURCE_EVENT,
)
from .event_summary import SubEvent, location_after_subevent

if TYPE_CHECKING:
    from .event import Event
    from .event_summary import EventSummary

_LOGGER = logging.getLogger(__name__)


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an ISO timestamp from the API and normalise it to UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass
class Pet:
    """Data representing a pet."""

    rfid_code: str
    location: str
    last_seen: datetime | None
    last_seen_event: Event | None = None
    last_seen_summary: EventSummary | None = None
    label: str | None = None
    location_source: str | None = None
    location_updated_at: datetime | None = None
    last_action: str | None = None
    last_direction: str | None = None
    last_event_id: int | None = None
    device_ids: set[str] = field(default_factory=set)

    def update_from_subevent(self, subevent: SubEvent) -> None:
        """Update pet data from a subevent."""
        self.last_action = str(subevent.action)
        self.last_direction = str(subevent.direction)
        self.location_source = ONLYCAT_LOCATION_SOURCE_EVENT
        location = location_after_subevent(subevent)
        if location == ONLYCAT_LOCATION_INSIDE:
            self.location = STATE_HOME
        elif location == ONLYCAT_LOCATION_OUTSIDE:
            self.location = STATE_NOT_HOME
        _LOGGER.debug(
            "Updated pet %s location to %s based on %s",
            self.rfid_code,
            self.location,
            subevent.summary_key,
        )

    def update_from_last_seen(self, last_seen: dict) -> None:
        """
        Update pet data from a getRfidLastSeenByDevice entry.

        The server's ``locationUpdatedAt`` decides whether its location is
        newer than the last location change we know about. This keeps a manual
        change made in HA from being overwritten by an older app snapshot,
        while still applying newer events or manual corrections from the app.
        """
        event_timestamp = _parse_timestamp(last_seen.get("eventTimestamp"))
        location_updated_at = (
            _parse_timestamp(last_seen.get("locationUpdatedAt")) or event_timestamp
        )
        server_is_stale = (
            self.location_updated_at is not None
            and location_updated_at is not None
            and location_updated_at < self.location_updated_at
        )

        if server_is_stale:
            _LOGGER.debug(
                "Ignoring stale location for pet %s (server %s, local %s)",
                self.rfid_code,
                location_updated_at,
                self.location_updated_at,
            )
        else:
            self.last_event_id = last_seen.get("eventId", self.last_event_id)
            subevent_data = last_seen.get("lastSubevent")
            subevent = (
                SubEvent.from_api_response(subevent_data) if subevent_data else None
            )
            if subevent is not None:
                self.last_action = str(subevent.action)
                self.last_direction = str(subevent.direction)

            location = last_seen.get("location")
            if location == ONLYCAT_LOCATION_INSIDE:
                self.location = STATE_HOME
            elif location == ONLYCAT_LOCATION_OUTSIDE:
                self.location = STATE_NOT_HOME
            elif subevent is not None:
                self.update_from_subevent(subevent)
            self.location_source = last_seen.get("locationSource", self.location_source)
            if location_updated_at is not None:
                self.location_updated_at = location_updated_at

        if event_timestamp is not None:
            if not server_is_stale and (
                self.last_seen is None or event_timestamp >= self.last_seen
            ):
                self.last_seen = event_timestamp
        elif self.last_seen is None and not server_is_stale:
            self.last_seen = datetime.min.replace(tzinfo=UTC)
