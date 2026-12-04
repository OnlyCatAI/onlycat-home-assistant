"""Tests for OnlyCat pet tracker."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import STATE_HOME, STATE_NOT_HOME
from homeassistant.helpers.restore_state import RestoreEntity

from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.pet import Pet
from custom_components.onlycat.device_tracker import OnlyCatPetTracker


@pytest.mark.asyncio
async def test_pet_listener_lifecycle() -> None:
    """Test that the tracker only listens to pet updates while added to hass."""
    store = EventStore(api_client=AsyncMock())
    pet = Pet(rfid_code="RFID-1", location=STATE_HOME, last_seen=None)
    store.add_pet(pet)
    tracker = OnlyCatPetTracker(pet=pet, event_store=store)
    tracker.async_write_ha_state = MagicMock()

    # Not added to hass yet (e.g. disabled entity): updates must not reach it
    await store.run_pet_listeners(pet.rfid_code)
    tracker.async_write_ha_state.assert_not_called()

    with (
        patch.object(RestoreEntity, "async_added_to_hass", AsyncMock()),
        patch.object(
            OnlyCatPetTracker, "async_get_last_state", AsyncMock(return_value=None)
        ),
    ):
        await tracker.async_added_to_hass()
    await store.run_pet_listeners(pet.rfid_code)
    tracker.async_write_ha_state.assert_called_once()

    # Removed from hass: updates must not reach it anymore
    for remove_callback in tracker._on_remove or []:  # noqa: SLF001
        remove_callback()
    await store.run_pet_listeners(pet.rfid_code)
    tracker.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_manual_update_location_is_sent_to_api() -> None:
    """Test that a manual location change in HA is sent to the OnlyCat API."""
    store = EventStore(api_client=AsyncMock())
    store.send_set_pet_location = AsyncMock()
    pet = Pet(rfid_code="RFID-1", location=STATE_HOME, last_seen=None)
    store.add_pet(pet)
    tracker = OnlyCatPetTracker(pet=pet, event_store=store)
    tracker.async_write_ha_state = MagicMock()

    await tracker.manual_update_location(STATE_NOT_HOME)
    assert pet.location == STATE_NOT_HOME
    store.send_set_pet_location.assert_awaited_once_with(pet, STATE_NOT_HOME)

    store.send_set_pet_location.reset_mock()
    await tracker.manual_update_location("somewhere")
    store.send_set_pet_location.assert_not_awaited()
