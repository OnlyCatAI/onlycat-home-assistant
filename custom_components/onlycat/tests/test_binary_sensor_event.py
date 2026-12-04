"""Tests for the OnlyCat flap event binary sensor."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.onlycat.binary_sensor_event import OnlyCatEventSensor
from custom_components.onlycat.data.event import Event
from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.event_summary import EventSummary, SubEvent

DEVICE_ID = "OC-00000000001"


def _sensor() -> OnlyCatEventSensor:
    device = SimpleNamespace(device_id=DEVICE_ID, description="Flap")
    sensor = OnlyCatEventSensor(device=device, event_store=EventStore(AsyncMock()))
    sensor.async_write_ha_state = MagicMock()
    return sensor


def _summary(*subevents: dict, event_id: int = 1) -> EventSummary:
    return EventSummary(
        device_id=DEVICE_ID,
        event_id=event_id,
        subevents=[SubEvent.from_api_response(subevent) for subevent in subevents],
        is_final=True,
    )


@pytest.mark.asyncio
async def test_event_attributes_are_snake_case() -> None:
    """Test that an event is exposed with snake_case attribute names."""
    sensor = _sensor()
    await sensor.on_event_update(
        Event(device_id=DEVICE_ID, event_id=1, rfid_codes=["RFID-1"])
    )
    attributes = sensor.extra_state_attributes
    assert attributes["event_id"] == 1
    assert attributes["rfid_codes"] == ["RFID-1"]
    assert "event_trigger_source" in attributes
    assert "event_classification" in attributes
    assert all(key == key.lower() for key in attributes)


@pytest.mark.asyncio
async def test_same_event_does_not_turn_sensor_on_again() -> None:
    """Test that only a new event ID turns the sensor on."""
    sensor = _sensor()
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1))
    assert sensor.is_on is True
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1, frame_count=10))
    assert sensor.is_on is False
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1))
    assert sensor.is_on is False
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=2))
    assert sensor.is_on is True


@pytest.mark.asyncio
async def test_unknown_cat_after_known_cat_clears_rfid_code() -> None:
    """Test that rfid_code and unknown_cat describe the same subevent."""
    sensor = _sensor()
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1))
    await sensor.on_event_summary_update(
        _summary(
            {"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "INWARD"},
            {"action": "PEEK", "direction": "OUTWARD"},
        )
    )
    attributes = sensor.extra_state_attributes
    assert attributes["rfid_code"] is None
    assert attributes["unknown_cat"] is True
    assert attributes["action"] == "PEEK"
    assert attributes["direction"] == "OUTWARD"
    assert attributes["summary_key"] == "peek.outward"


@pytest.mark.asyncio
async def test_known_cat_summary() -> None:
    """Test a summary for a known cat."""
    sensor = _sensor()
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1))
    await sensor.on_event_summary_update(
        _summary({"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "INWARD"})
    )
    attributes = sensor.extra_state_attributes
    assert attributes["rfid_code"] == "RFID-1"
    assert attributes["unknown_cat"] is False
    assert attributes["summary_key"] == "transit.inward"


@pytest.mark.asyncio
async def test_summary_for_other_event_ignored() -> None:
    """Test that a summary for another event does not change the attributes."""
    sensor = _sensor()
    await sensor.on_event_update(Event(device_id=DEVICE_ID, event_id=1))
    await sensor.on_event_summary_update(
        _summary(
            {"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "INWARD"},
            event_id=2,
        )
    )
    assert "rfid_code" not in sensor.extra_state_attributes
