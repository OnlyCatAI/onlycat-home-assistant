"""Custom types for onlycat representing a flap event summary."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, fields
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from .const import (
    ONLYCAT_DIRECTION_INWARD,
    ONLYCAT_DIRECTION_OUTWARD,
    ONLYCAT_LOCATION_INSIDE,
    ONLYCAT_LOCATION_OUTSIDE,
    ONLYCAT_SUBEVENT_ACTION_BREACH,
    ONLYCAT_SUBEVENT_ACTION_DENY,
    ONLYCAT_SUBEVENT_ACTION_PEEK,
    ONLYCAT_SUBEVENT_ACTION_TRANSIT,
)

if TYPE_CHECKING:
    from .event import Event

_LOGGER = logging.getLogger(__name__)


class SubEventDirection(StrEnum):
    """Enum representing the direction of a subevent."""

    UNKNOWN = "UNKNOWN"
    INWARD = ONLYCAT_DIRECTION_INWARD
    OUTWARD = ONLYCAT_DIRECTION_OUTWARD

    @classmethod
    def _missing_(cls, value: str) -> SubEventDirection:
        """Handle missing enum values in case of API extensions."""
        _LOGGER.warning("Unknown subevent direction: %s", value)
        return cls.UNKNOWN


class SubEventAction(StrEnum):
    """Enum representing what happened during a subevent."""

    UNKNOWN = "UNKNOWN"
    PEEK = ONLYCAT_SUBEVENT_ACTION_PEEK
    TRANSIT = ONLYCAT_SUBEVENT_ACTION_TRANSIT
    DENY = ONLYCAT_SUBEVENT_ACTION_DENY
    BREACH = ONLYCAT_SUBEVENT_ACTION_BREACH

    @classmethod
    def _missing_(cls, value: str) -> SubEventAction:
        """Handle missing enum values in case of API extensions."""
        _LOGGER.warning("Unknown subevent action: %s", value)
        return cls.UNKNOWN


EVENT_OPTIONS: tuple[str, ...] = (
    "transit_inward",
    "transit_outward",
    "breach_inward",
    "breach_outward",
    "peek_inward",
    "peek_outward",
    "deny_inward",
    "deny_outward",
    "unknown",
)


def location_after_subevent(subevent: SubEvent | None) -> str | None:
    """
    Return where a cat is left after a subevent.

    Mirrors OnlyCat's own ``getRfidLastSeenLocationFromSubevent``: a transit or
    breach moves the cat through the flap, while a peek or deny leaves it where
    it already was. The direction therefore inverts for peek and deny.
    """
    if subevent is None:
        return None
    action = str(subevent.action)
    direction = str(subevent.direction)
    if action in (ONLYCAT_SUBEVENT_ACTION_TRANSIT, ONLYCAT_SUBEVENT_ACTION_BREACH):
        if direction == ONLYCAT_DIRECTION_INWARD:
            return ONLYCAT_LOCATION_INSIDE
        if direction == ONLYCAT_DIRECTION_OUTWARD:
            return ONLYCAT_LOCATION_OUTSIDE
    if action in (ONLYCAT_SUBEVENT_ACTION_PEEK, ONLYCAT_SUBEVENT_ACTION_DENY):
        if direction == ONLYCAT_DIRECTION_INWARD:
            return ONLYCAT_LOCATION_OUTSIDE
        if direction == ONLYCAT_DIRECTION_OUTWARD:
            return ONLYCAT_LOCATION_INSIDE
    return None


class SubEvent:
    """Data representing a subevent of an OnlyCat flap event summary."""

    start_frame_index: int
    end_frame_index: int
    rfid_code: str | None
    direction: SubEventDirection
    action: SubEventAction

    @property
    def summary_key(self) -> str:
        """Return the summary key used by the OnlyCat app, e.g. ``peek.inward``."""
        action = str(self.action).lower()
        direction = str(self.direction).lower()
        return f"{action}.{direction}"

    @property
    def option(self) -> str:
        """Return the enum sensor option for this subevent, e.g. ``peek_inward``."""
        action = str(self.action).lower()
        direction = str(self.direction).lower()
        option = f"{action}_{direction}"
        return option if option in EVENT_OPTIONS else "unknown"

    @classmethod
    def from_api_response(cls, api_subevent: dict) -> SubEvent | None:
        """
        Create a SubEvent instance from API response data.

        Only ``action`` and ``direction`` are required. ``rfidCode`` is absent
        or null for a cat the flap does not know, which is precisely the
        "unknown visitor" case we want to keep instead of dropping.
        """
        if not api_subevent:
            return None
        action = api_subevent.get("action")
        direction = api_subevent.get("direction")
        if action is None or direction is None:
            _LOGGER.warning(
                "Skipping incomplete subevent in API response: %s", api_subevent
            )
            return None
        subevent = cls()
        subevent.start_frame_index = api_subevent.get("startFrameIndex")
        subevent.end_frame_index = api_subevent.get("endFrameIndex")
        subevent.rfid_code = api_subevent.get("rfidCode") or None
        subevent.direction = SubEventDirection(direction)
        subevent.action = SubEventAction(action)
        return subevent


@dataclass
class EventSummary:
    """Data representing an OnlyCat flap event summary."""

    device_id: str
    event_id: int
    subevents: list[SubEvent] = field(default_factory=list)
    processed_frame_count: int | None = None
    invalidated_at: None = None
    processing_at: None = None
    processing_by: None = None
    timestamp: datetime | None = None
    is_final: bool = False

    @classmethod
    def from_api_response(cls, api_summary: dict) -> EventSummary | None:
        """Create an Event instance from API response data."""
        api_summary = api_summary.get("body", api_summary)
        timestamp_str = api_summary.get("timestamp")
        if "deviceId" not in api_summary or "eventId" not in api_summary:
            return None
        device_id = api_summary.get("deviceId")
        event_id = api_summary.get("eventId")
        processed_frame_count = api_summary.get("processedFrameCount")
        invalidated_at = api_summary.get("invalidatedAt")
        processing_at = api_summary.get("processingAt")
        processing_by = api_summary.get("processingBy")
        subevents = []
        for subevent_data in api_summary.get("subevents", []):
            subevent = SubEvent.from_api_response(subevent_data)
            if subevent:
                subevents.append(subevent)
        return cls(
            device_id=device_id,
            event_id=event_id,
            subevents=subevents,
            processed_frame_count=processed_frame_count,
            invalidated_at=invalidated_at,
            processing_at=processing_at,
            processing_by=processing_by,
            timestamp=datetime.fromisoformat(timestamp_str) if timestamp_str else None,
        )

    def is_final_for(self, event: Event | None) -> bool:
        """
        Return whether this summary has processed the whole event.

        A summary is provisional until it has processed every frame of the
        event. OnlyCat may still demote a TRANSIT to a PEEK at that point, so
        the app only acts on a final summary.
        """
        if event is None or event.frame_count is None:
            return False
        if self.processed_frame_count is None:
            return False
        return self.processed_frame_count >= event.frame_count

    def update_from(self, updated_summary: EventSummary) -> None:
        """Update the event summary with data from another event summary instance."""
        if updated_summary is None:
            return
        for obj_field in fields(self):
            new_value = getattr(updated_summary, obj_field.name, None)
            if new_value is not None:
                setattr(self, obj_field.name, new_value)
