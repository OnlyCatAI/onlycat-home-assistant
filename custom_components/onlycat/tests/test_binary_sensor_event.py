"""Tests for the OnlyCat flap event sensor."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.onlycat.binary_sensor_event import OnlyCatEventSensor
from custom_components.onlycat.data.event import Event, EventTriggerSource
from custom_components.onlycat.data.event_summary import EventSummary

DEVICE_ID = "OC-00000000001"


def _event(event_id: int, frame_count: int | None = None) -> Event:
    return Event(
        device_id=DEVICE_ID,
        event_id=event_id,
        frame_count=frame_count,
        event_trigger_source=EventTriggerSource.OUTDOOR_MOTION,
    )


def _unknown_cat_summary(event_id: int) -> EventSummary:
    return EventSummary.from_api_response(
        {
            "deviceId": DEVICE_ID,
            "eventId": event_id,
            "processedFrameCount": 20,
            "subevents": [{"action": "PEEK", "direction": "INWARD"}],
        }
    )


@pytest.mark.asyncio
async def test_summary_attributes_kept_until_next_event() -> None:
    """Test that summary attributes survive event updates of the same event."""
    sensor = OnlyCatEventSensor(
        device=SimpleNamespace(device_id=DEVICE_ID), event_store=MagicMock()
    )
    sensor.async_write_ha_state = MagicMock()

    await sensor.on_event_update(_event(1))
    await sensor.on_event_summary_update(_unknown_cat_summary(1))
    assert sensor.is_on
    assert sensor.extra_state_attributes["unknownCat"] is True

    # The event concludes: the sensor turns off, the summary attributes stay
    await sensor.on_event_update(_event(1, frame_count=121))
    assert not sensor.is_on
    assert sensor.extra_state_attributes["unknownCat"] is True
    assert sensor.extra_state_attributes["action"] == "PEEK"
    assert sensor.extra_state_attributes["direction"] == "INWARD"

    # A new event starts: the attributes of the previous event are gone
    await sensor.on_event_update(_event(2))
    assert sensor.is_on
    assert sensor.extra_state_attributes["eventId"] == 2  # noqa: PLR2004
    assert "unknownCat" not in sensor.extra_state_attributes
    assert "action" not in sensor.extra_state_attributes
