"""Tests for OnlyCat pets."""

from datetime import UTC, datetime

from homeassistant.const import STATE_HOME, STATE_NOT_HOME

from custom_components.onlycat.data.event_summary import SubEvent
from custom_components.onlycat.data.pet import Pet

LAST_SEEN = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
EVENT_ID = 42


def _pet(location: str = STATE_NOT_HOME) -> Pet:
    return Pet(rfid_code="RFID-1", location=location, last_seen=None)


def test_last_seen_server_location_wins() -> None:
    """Test that the server's location wins over the last subevent."""
    pet = _pet()
    pet.update_from_last_seen(
        {
            "eventTimestamp": "2026-12-03T15:14:30.000Z",
            "lastSubevent": {"action": "TRANSIT", "direction": "OUTWARD"},
            "location": "INSIDE",
            "locationSource": "MANUAL",
            "eventId": EVENT_ID,
        }
    )
    assert pet.location == STATE_HOME
    assert pet.location_source == "MANUAL"
    assert pet.last_event_id == EVENT_ID
    assert pet.last_action == "TRANSIT"
    assert pet.last_direction == "OUTWARD"


def test_last_seen_location_from_subevent() -> None:
    """Test that the last subevent decides without a server location."""
    pet = _pet(STATE_HOME)
    pet.update_from_last_seen(
        {
            "eventTimestamp": "2026-12-03T15:14:30.000Z",
            "lastSubevent": {"action": "TRANSIT", "direction": "OUTWARD"},
        }
    )
    assert pet.location == STATE_NOT_HOME


def test_last_seen_unparsable_timestamp() -> None:
    """Test that an unparsable timestamp falls back to datetime.min."""
    pet = _pet()
    pet.update_from_last_seen({"eventTimestamp": "not a timestamp"})
    assert pet.last_seen == datetime.min.replace(tzinfo=UTC)


def test_last_seen_missing_timestamp_keeps_last_seen() -> None:
    """Test that a missing timestamp keeps an existing last_seen."""
    pet = _pet()
    pet.last_seen = LAST_SEEN
    pet.update_from_last_seen({"location": "INSIDE"})
    assert pet.last_seen == LAST_SEEN
    assert pet.location == STATE_HOME


def test_last_seen_older_server_state_keeps_manual_location() -> None:
    """Test that an older server state does not overwrite a manual HA change."""
    pet = _pet(STATE_HOME)
    pet.last_seen = LAST_SEEN
    pet.location_updated_at = LAST_SEEN
    pet.location_source = "MANUAL"
    pet.update_from_last_seen(
        {
            "eventTimestamp": "2026-11-30T12:00:00.000Z",
            "location": "OUTSIDE",
            "locationSource": "EVENT",
            "locationUpdatedAt": "2026-11-30T12:00:00.000Z",
        }
    )
    assert pet.location == STATE_HOME
    assert pet.location_source == "MANUAL"
    assert pet.last_seen == LAST_SEEN
    assert pet.location_updated_at == LAST_SEEN


def test_update_from_subevent() -> None:
    """Test that peek and deny keep the location while breach moves it."""
    pet = _pet(STATE_HOME)
    pet.update_from_subevent(
        SubEvent.from_api_response({"action": "PEEK", "direction": "OUTWARD"})
    )
    assert pet.location == STATE_HOME
    pet.update_from_subevent(
        SubEvent.from_api_response({"action": "DENY", "direction": "OUTWARD"})
    )
    assert pet.location == STATE_HOME
    pet.update_from_subevent(
        SubEvent.from_api_response({"action": "BREACH", "direction": "OUTWARD"})
    )
    assert pet.location == STATE_NOT_HOME
