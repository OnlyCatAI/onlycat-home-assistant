"""Tests for EventStore."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, call

import pytest
from homeassistant.const import STATE_HOME, STATE_NOT_HOME

from custom_components.onlycat.data.event import Event
from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.pet import Pet


@pytest.mark.asyncio
async def test_run_listeners_no_current_event() -> None:
    """Test run_listeners when listeners are registered but no event data exists."""
    api_client = AsyncMock()
    store = EventStore(api_client)

    device_id = "OC-00000000001"

    # Register 7 listeners, matching the entity types that call add_event_listener
    listener_lock = AsyncMock(name="lock_on_event_update")
    listener_contraband = AsyncMock(name="contraband_on_event_update")
    listener_event = AsyncMock(name="event_on_event_update")
    listener_human = AsyncMock(name="human_on_event_update")
    listener_camera = AsyncMock(name="camera_on_event_update")
    listener_image = AsyncMock(name="image_on_event_update")
    listener_device_tracker = AsyncMock(name="device_tracker_on_event_update")

    store.add_event_listener(device_id, listener_lock)
    store.add_event_listener(device_id, listener_contraband)
    store.add_event_listener(device_id, listener_event)
    store.add_event_listener(device_id, listener_human)
    store.add_event_listener(device_id, listener_camera)
    store.add_event_listener(device_id, listener_image)
    store.add_event_listener(device_id, listener_device_tracker)

    # _current_events and _current_images are empty — no event data yet
    assert store._current_events == {}  # noqa: SLF001
    assert store._current_images == {}  # noqa: SLF001

    await store.run_event_listeners(device_id)

    # No callback should have been called since there is no event for this device
    listener_lock.assert_not_called()
    listener_contraband.assert_not_called()
    listener_event.assert_not_called()
    listener_human.assert_not_called()
    listener_camera.assert_not_called()
    listener_image.assert_not_called()
    listener_device_tracker.assert_not_called()


@pytest.mark.asyncio
async def test_run_listeners_never_calls_with_none() -> None:
    """
    Test that listeners are never called with None as the event parameter.

    Covers two scenarios:
    1. _current_events has an explicit None value for the device.
    2. _current_events has a real Event — callbacks should receive it, not None.
    """
    api_client = AsyncMock()
    store = EventStore(api_client)

    device_id = "OC-00000000001"

    listener_lock = AsyncMock(name="lock_on_event_update")
    listener_contraband = AsyncMock(name="contraband_on_event_update")
    listener_event = AsyncMock(name="event_on_event_update")
    listener_human = AsyncMock(name="human_on_event_update")
    listener_camera = AsyncMock(name="camera_on_event_update")
    listener_image = AsyncMock(name="image_on_event_update")
    listener_device_tracker = AsyncMock(name="device_tracker_on_event_update")

    all_listeners = [
        listener_lock,
        listener_contraband,
        listener_event,
        listener_human,
        listener_camera,
        listener_image,
        listener_device_tracker,
    ]

    store.add_event_listener(device_id, listener_lock)
    store.add_event_listener(device_id, listener_contraband)
    store.add_event_listener(device_id, listener_event)
    store.add_event_listener(device_id, listener_human)
    store.add_event_listener(device_id, listener_camera)
    store.add_event_listener(device_id, listener_image)
    store.add_event_listener(device_id, listener_device_tracker)

    # Scenario 1: _current_events entry is explicitly None
    store._current_events[device_id] = None  # noqa: SLF001

    await store.run_event_listeners(device_id)

    for listener in all_listeners:
        listener.assert_not_called()

    # Scenario 2: _current_events has a real Event — ensure it's passed, not None
    real_event = Event(device_id=device_id, event_id=42)
    store._current_events[device_id] = real_event  # noqa: SLF001

    await store.run_event_listeners(device_id)

    for listener in all_listeners:
        listener.assert_called_once_with(real_event)
        # Verify the argument was never None in any call
        for c in listener.call_args_list:
            assert c != call(None), "Listener must never be called with None"


@pytest.mark.asyncio
async def test_remove_listeners() -> None:
    """Test that the functions returned by add_*_listener remove the listener."""
    store = EventStore(api_client=AsyncMock())
    device_id = "OC-TEST-123"
    rfid_code = "RFID-1"
    store._current_events[device_id] = Event(device_id=device_id, event_id=1)  # noqa: SLF001
    store.add_pet(Pet(rfid_code=rfid_code, location="home", last_seen=None))
    event_listener = AsyncMock()
    pet_listener = AsyncMock()

    remove_event_listener = store.add_event_listener(device_id, event_listener)
    remove_pet_listener = store.add_pet_listener(rfid_code, pet_listener)
    remove_event_listener()
    remove_pet_listener()
    # Removing twice must be a no-op
    remove_event_listener()
    remove_pet_listener()

    await store.run_event_listeners(device_id)
    await store.run_pet_listeners(rfid_code)

    event_listener.assert_not_called()
    pet_listener.assert_not_called()


@pytest.mark.asyncio
async def test_listener_removed_during_run() -> None:
    """Test that a listener removing itself while running does not skip others."""
    store = EventStore(api_client=AsyncMock())
    device_id = "OC-TEST-123"
    event = Event(device_id=device_id, event_id=1)
    store._current_events[device_id] = event  # noqa: SLF001
    remove_first = None

    async def first_listener(_: Event) -> None:
        remove_first()

    second_listener = AsyncMock()
    remove_first = store.add_event_listener(device_id, first_listener)
    store.add_event_listener(device_id, second_listener)

    await store.run_event_listeners(device_id)

    second_listener.assert_called_once_with(event)


@pytest.mark.asyncio
async def test_send_set_pet_location() -> None:
    """Test that a location change is sent to every device the pet is known on."""
    api_client = AsyncMock()
    store = EventStore(api_client)
    pet = Pet(rfid_code="RFID-1", location=STATE_HOME, last_seen=None)
    pet.device_ids.update({"OC-1", "OC-2"})

    await store.send_set_pet_location(pet, STATE_NOT_HOME)

    api_client.send_message.assert_has_awaits(
        [
            call(
                "setRfidLastSeenLocation",
                {"deviceId": device_id, "rfidCode": "RFID-1", "location": "OUTSIDE"},
            )
            for device_id in ("OC-1", "OC-2")
        ],
        any_order=True,
    )

    api_client.send_message.reset_mock()
    await store.send_set_pet_location(pet, STATE_HOME)
    for sent in api_client.send_message.await_args_list:
        assert sent.args[1]["location"] == "INSIDE"


@pytest.mark.asyncio
async def test_on_rfid_last_seen_update() -> None:
    """Test that an rfidLastSeenUpdate push updates the pet and its listeners."""
    store = EventStore(AsyncMock())
    pet = Pet(rfid_code="123456789012345", location=STATE_NOT_HOME, last_seen=None)
    store.add_pet(pet)
    listener = AsyncMock()
    store.add_pet_listener(pet.rfid_code, listener)

    await store.on_rfid_last_seen_update(
        {
            "deviceId": "OC-00000000001",
            "rfidCode": "123456789012345",
            "type": "update",
            "timestamp": "2026-12-04T07:15:49.794Z",
            "body": {
                "deviceId": "OC-00000000001",
                "rfidCode": "123456789012345",
                "eventId": 14469,
                "eventTimestamp": "2026-12-03T15:14:30.000Z",
                "lastSubevent": {
                    "startFrameIndex": 9,
                    "endFrameIndex": 144,
                    "rfidCode": "123456789012345",
                    "direction": "OUTWARD",
                    "action": "DENY",
                },
                "location": "INSIDE",
                "locationSource": "MANUAL",
                "updatedAt": "2026-12-04T07:15:49.000Z",
                "locationUpdatedAt": "2026-12-04T07:15:50.000Z",
                "locationUpdatedByUserId": 1025,
                "hiddenAt": None,
                "hiddenEventId": None,
                "hiddenByUserId": None,
            },
        }
    )

    assert pet.location == STATE_HOME
    assert pet.location_source == "MANUAL"
    assert pet.device_ids == {"OC-00000000001"}
    listener.assert_awaited_once_with(pet)

    listener.reset_mock()
    await store.on_rfid_last_seen_update({"deviceId": "OC-00000000001"})
    listener.assert_not_awaited()


DEVICE_ID = "OC-00000000001"
EVENT_TIME = datetime(2026, 12, 3, 15, 14, 30, tzinfo=UTC)


def _summary(event_id: int, processed_frame_count: int) -> dict:
    return {
        "deviceId": DEVICE_ID,
        "eventId": event_id,
        "processedFrameCount": processed_frame_count,
        "subevents": [
            {"rfidCode": "RFID-1", "action": "TRANSIT", "direction": "OUTWARD"}
        ],
    }


def _event(event_id: int, timestamp: datetime = EVENT_TIME) -> Event:
    return Event(
        device_id=DEVICE_ID, event_id=event_id, frame_count=10, timestamp=timestamp
    )


def _store_with_pet() -> tuple[EventStore, Pet, AsyncMock, AsyncMock]:
    store = EventStore(AsyncMock())
    pet = Pet(rfid_code="RFID-1", location=STATE_HOME, last_seen=None)
    store.add_pet(pet)
    pet_listener = AsyncMock()
    summary_listener = AsyncMock()
    store.add_pet_listener(pet.rfid_code, pet_listener)
    store.add_event_summary_listener(DEVICE_ID, summary_listener)
    return store, pet, pet_listener, summary_listener


@pytest.mark.asyncio
async def test_summary_applied_when_event_arrives_later() -> None:
    """Test that a summary waiting for its event is applied once it arrives."""
    store, pet, pet_listener, summary_listener = _store_with_pet()
    notified_final = []
    summary_listener.side_effect = lambda summary: notified_final.append(
        summary.is_final
    )

    await store.on_get_event_summary(_summary(1, 10))
    assert pet.location == STATE_HOME
    pet_listener.assert_not_awaited()

    await store.on_get_event(_event(1))
    assert pet.location == STATE_NOT_HOME
    pet_listener.assert_awaited_once_with(pet)
    # Notified only once the summary became final, not while it was provisional
    assert notified_final == [True]


@pytest.mark.asyncio
async def test_final_summary_applied_after_event() -> None:
    """Test that a final summary after its event moves the pet."""
    store, pet, _, _ = _store_with_pet()
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 10))
    assert pet.location == STATE_NOT_HOME
    assert pet.last_event_id == 1


@pytest.mark.asyncio
async def test_non_final_summary_keeps_location() -> None:
    """Test that a summary that is still processing does not move the pet."""
    store, pet, pet_listener, _ = _store_with_pet()
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 5))
    assert pet.location == STATE_HOME
    pet_listener.assert_not_awaited()


@pytest.mark.asyncio
async def test_final_summary_applied_once() -> None:
    """Test that a final summary received twice is only applied once."""
    store, pet, pet_listener, _ = _store_with_pet()
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 10))
    pet.location = STATE_HOME
    await store.on_get_event_summary(_summary(1, 10))
    assert pet.location == STATE_HOME
    pet_listener.assert_awaited_once_with(pet)


@pytest.mark.asyncio
async def test_stale_summary_ignored() -> None:
    """Test that a summary of an older event does not replace the current one."""
    store, _, _, summary_listener = _store_with_pet()
    current = _event(2)
    await store.on_get_event(current)
    await store.on_get_event_summary(_summary(current.event_id, 10))
    summary_listener.reset_mock()

    await store.on_get_event_summary(_summary(1, 10))
    summary_listener.assert_not_awaited()
    await store.run_summary_listeners(DEVICE_ID)
    assert summary_listener.await_args.args[0].event_id == current.event_id


@pytest.mark.asyncio
async def test_get_event_without_rfid_codes() -> None:
    """Test that an event without RFID codes is handled."""
    store = EventStore(AsyncMock())
    event = _event(1)
    event.rfid_codes = None
    await store.on_get_event(event)
    assert store.get_current_event(DEVICE_ID) is event


@pytest.mark.asyncio
async def test_older_summary_keeps_app_correction() -> None:
    """Test that a summary of an older event keeps a newer app correction."""
    store, pet, _, _ = _store_with_pet()
    pet.update_from_last_seen(
        {
            "eventTimestamp": "2026-12-03T15:14:30.000Z",
            "location": "INSIDE",
            "locationSource": "MANUAL",
            "locationUpdatedAt": "2026-12-04T07:15:50.000Z",
        }
    )
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 10))
    assert pet.location == STATE_HOME
    assert pet.location_source == "MANUAL"


def _invalidation_update(event_id: int) -> dict:
    """Return an eventSummaryUpdate that only marks the summary invalidated."""
    return {
        "deviceId": DEVICE_ID,
        "eventId": event_id,
        "type": "update",
        "body": {
            "deviceId": DEVICE_ID,
            "eventId": event_id,
            "invalidatedAt": "2026-12-13T09:21:31.485Z",
        },
    }


@pytest.mark.asyncio
async def test_invalidation_only_update_ignored() -> None:
    """Test that an update without subevents keeps the final summary."""
    store, _, _, summary_listener = _store_with_pet()
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 10))
    summary_listener.reset_mock()

    await store.on_event_summary_update(_invalidation_update(1))
    summary_listener.assert_not_awaited()

    await store.run_summary_listeners(DEVICE_ID)
    summary = summary_listener.await_args.args[0]
    assert summary.is_final
    assert len(summary.subevents) == 1


@pytest.mark.asyncio
async def test_invalidation_before_final_keeps_subevents() -> None:
    """Test that an invalidation before the event concludes keeps the subevents."""
    store, pet, _, summary_listener = _store_with_pet()
    await store.on_get_event_summary(_summary(1, 10))
    await store.on_event_summary_update(_invalidation_update(1))
    await store.on_get_event(_event(1))

    assert pet.location == STATE_NOT_HOME
    summary_listener.assert_awaited_once()
    summary = summary_listener.await_args.args[0]
    assert summary.is_final
    assert len(summary.subevents) == 1


@pytest.mark.asyncio
async def test_summary_listeners_notified_once_per_event() -> None:
    """Test that a repeated final summary does not notify listeners again."""
    store, _, _, summary_listener = _store_with_pet()
    await store.on_get_event(_event(1))
    await store.on_get_event_summary(_summary(1, 10))
    await store.on_get_event_summary(_summary(1, 10))
    summary_listener.assert_awaited_once()


@pytest.mark.asyncio
async def test_event_listeners_run_before_summary_listeners() -> None:
    """Test that summary listeners run after event listeners on a final event."""
    store, _, _, summary_listener = _store_with_pet()
    calls = []
    event_listener = AsyncMock(side_effect=lambda _: calls.append("event"))
    summary_listener.side_effect = lambda _: calls.append("summary")
    store.add_event_listener(DEVICE_ID, event_listener)

    await store.on_get_event_summary(_summary(1, 10))
    await store.on_get_event(_event(1))

    assert calls == ["event", "summary"]
