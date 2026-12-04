"""Tests for the OnlyCat last event and last visitor sensors."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.event_summary import EventSummary, SubEvent
from custom_components.onlycat.sensor_last_event import (
    OnlyCatLastEventSensor,
    OnlyCatLastVisitorSensor,
)

DEVICE_ID = "OC-00000000001"


def _sensors() -> tuple[EventStore, OnlyCatLastEventSensor, OnlyCatLastVisitorSensor]:
    store = EventStore(AsyncMock())
    device = SimpleNamespace(device_id=DEVICE_ID, description="Flap")
    last_event = OnlyCatLastEventSensor(device=device, event_store=store)
    last_visitor = OnlyCatLastVisitorSensor(device=device, event_store=store)
    last_event.async_write_ha_state = MagicMock()
    last_visitor.async_write_ha_state = MagicMock()
    return store, last_event, last_visitor


def _summary(*subevents: dict, is_final: bool = True) -> EventSummary:
    return EventSummary(
        device_id=DEVICE_ID,
        event_id=1,
        subevents=[SubEvent.from_api_response(subevent) for subevent in subevents],
        is_final=is_final,
    )


@pytest.mark.asyncio
async def test_non_final_summary_ignored() -> None:
    """Test that a summary that is still processing is not shown."""
    _, last_event, last_visitor = _sensors()
    summary = _summary(
        {"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "INWARD"},
        is_final=False,
    )
    await last_event.on_event_summary(summary)
    await last_visitor.on_event_summary(summary)
    last_event.async_write_ha_state.assert_not_called()
    last_visitor.async_write_ha_state.assert_not_called()
    assert last_event.native_value is None
    assert last_visitor.native_value is None


@pytest.mark.asyncio
async def test_summary_without_subevents() -> None:
    """Test a final summary without subevents."""
    _, last_event, last_visitor = _sensors()
    await last_event.on_event_summary(_summary())
    await last_visitor.on_event_summary(_summary())
    assert last_event.native_value == "unknown"
    assert last_event.extra_state_attributes["action"] is None
    assert last_event.extra_state_attributes["unknown_cat"] is False
    assert last_visitor.native_value is None


@pytest.mark.asyncio
async def test_unknown_cat() -> None:
    """Test that a subevent without RFID is shown as an unknown cat."""
    _, last_event, last_visitor = _sensors()
    summary = _summary({"action": "PEEK", "direction": "INWARD"})
    await last_event.on_event_summary(summary)
    await last_visitor.on_event_summary(summary)
    assert last_event.native_value == "peek_inward"
    assert last_event.extra_state_attributes["unknown_cat"] is True
    assert last_event.extra_state_attributes["rfid_code"] is None
    assert last_event.extra_state_attributes["cat"] is None
    assert last_visitor.native_value == "unknown_cat"
    assert last_visitor.extra_state_attributes["unknown_cat"] is True
    assert last_visitor.extra_state_attributes["rfid_code"] is None


@pytest.mark.asyncio
async def test_known_cat_label_and_fallback() -> None:
    """Test that a known cat shows its label, or its RFID without a label."""
    store, last_event, last_visitor = _sensors()
    summary = _summary(
        {"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "OUTWARD"}
    )

    await last_event.on_event_summary(summary)
    await last_visitor.on_event_summary(summary)
    assert last_event.extra_state_attributes["cat"] == "RFID-1"
    assert last_visitor.native_value == "RFID-1"

    store.get_pet_by_rfid("RFID-1").label = "Minka"
    await last_event.on_event_summary(summary)
    await last_visitor.on_event_summary(summary)
    assert last_event.native_value == "transit_outward"
    assert last_event.extra_state_attributes["cat"] == "Minka"
    assert last_event.extra_state_attributes["unknown_cat"] is False
    assert last_visitor.native_value == "Minka"
