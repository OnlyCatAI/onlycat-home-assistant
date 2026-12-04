"""Tests for OnlyCat event summaries and subevents."""

from datetime import UTC, datetime

import pytest

from custom_components.onlycat.data.event import Event
from custom_components.onlycat.data.event_summary import (
    EventSummary,
    SubEvent,
    SubEventAction,
    SubEventDirection,
    location_after_subevent,
)


def _subevent(action: str, direction: str, rfid_code: str | None = None) -> SubEvent:
    return SubEvent.from_api_response(
        {"action": action, "direction": direction, "rfidCode": rfid_code}
    )


@pytest.mark.parametrize(
    ("action", "direction", "location"),
    [
        ("TRANSIT", "INWARD", "INSIDE"),
        ("TRANSIT", "OUTWARD", "OUTSIDE"),
        ("BREACH", "INWARD", "INSIDE"),
        ("BREACH", "OUTWARD", "OUTSIDE"),
        ("PEEK", "INWARD", "OUTSIDE"),
        ("PEEK", "OUTWARD", "INSIDE"),
        ("DENY", "INWARD", "OUTSIDE"),
        ("DENY", "OUTWARD", "INSIDE"),
        ("SOMETHING_NEW", "INWARD", None),
        ("TRANSIT", "SIDEWAYS", None),
    ],
)
def test_location_after_subevent(
    action: str, direction: str, location: str | None
) -> None:
    """Test where a cat is left after each action and direction."""
    assert location_after_subevent(_subevent(action, direction)) == location


def test_location_after_no_subevent() -> None:
    """Test that no subevent gives no location."""
    assert location_after_subevent(None) is None


@pytest.mark.parametrize(
    "api_subevent",
    [
        {"action": "TRANSIT", "direction": "INWARD"},
        {"action": "TRANSIT", "direction": "INWARD", "rfidCode": None},
        {"action": "TRANSIT", "direction": "INWARD", "rfidCode": ""},
    ],
)
def test_subevent_without_rfid_is_kept(api_subevent: dict) -> None:
    """Test that an unknown visitor is kept with no RFID code."""
    subevent = SubEvent.from_api_response(api_subevent)
    assert subevent is not None
    assert subevent.rfid_code is None


@pytest.mark.parametrize(
    "api_subevent",
    [
        {"direction": "INWARD", "rfidCode": "RFID-1"},
        {"action": "TRANSIT", "rfidCode": "RFID-1"},
        {},
        None,
    ],
)
def test_incomplete_subevent_is_skipped(api_subevent: dict | None) -> None:
    """Test that a subevent without action or direction is dropped."""
    assert SubEvent.from_api_response(api_subevent) is None


def test_subevent_unknown_values() -> None:
    """Test that new API values map to UNKNOWN instead of raising."""
    subevent = _subevent("SOMETHING_NEW", "SIDEWAYS")
    assert subevent.action == SubEventAction.UNKNOWN
    assert subevent.direction == SubEventDirection.UNKNOWN
    assert subevent.option == "unknown"


def test_subevent_option_and_summary_key() -> None:
    """Test the sensor option and the app's summary key."""
    subevent = _subevent("PEEK", "INWARD")
    assert subevent.option == "peek_inward"
    assert subevent.summary_key == "peek.inward"


@pytest.mark.parametrize(
    ("event", "processed_frame_count", "is_final"),
    [
        (None, 10, False),
        (Event(frame_count=None), 10, False),
        (Event(frame_count=10), None, False),
        (Event(frame_count=10), 9, False),
        (Event(frame_count=10), 10, True),
        (Event(frame_count=10), 11, True),
    ],
)
def test_is_final_for(
    event: Event | None,
    processed_frame_count: int | None,
    is_final: bool,  # noqa: FBT001
) -> None:
    """Test that a summary is only final once every frame is processed."""
    summary = EventSummary(
        device_id="OC-1", event_id=1, processed_frame_count=processed_frame_count
    )
    assert summary.is_final_for(event) is is_final


def test_summary_timestamp_from_body() -> None:
    """Test that the timestamp is read from inside the body of an update."""
    summary = EventSummary.from_api_response(
        {
            "deviceId": "OC-1",
            "eventId": 1,
            "timestamp": "2026-12-04T08:00:00.000Z",
            "body": {
                "deviceId": "OC-1",
                "eventId": 1,
                "timestamp": "2026-12-03T15:14:30.000Z",
            },
        }
    )
    assert summary.timestamp == datetime(2026, 12, 3, 15, 14, 30, tzinfo=UTC)
