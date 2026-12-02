"""Custom types for onlycat representing a pet."""

from __future__ import annotations

import logging
from dataclasses import dataclass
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
    last_action: str | None = None
    last_direction: str | None = None
    last_event_id: int | None = None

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

        The server's explicit ``location`` wins, because it also carries
        manual corrections made in the OnlyCat app. The last subevent is only
        used when the server has no location.
        """
        self.last_event_id = last_seen.get("eventId", self.last_event_id)
        self.location_source = last_seen.get("locationSource", self.location_source)
        subevent_data = last_seen.get("lastSubevent")
        subevent = SubEvent.from_api_response(subevent_data) if subevent_data else None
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

        event_timestamp = last_seen.get("eventTimestamp")
        if event_timestamp is not None:
            try:
                self.last_seen = datetime.fromisoformat(event_timestamp)
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "Unable to parse last seen timestamp for pet %s: %s",
                    self.rfid_code,
                    event_timestamp,
                )
                self.last_seen = datetime.min.replace(tzinfo=UTC)
        elif self.last_seen is None:
            self.last_seen = datetime.min.replace(tzinfo=UTC)
