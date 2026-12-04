"""Tracker platform for OnlyCat."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from homeassistant.components.device_tracker import (
    SourceType,
    TrackerEntity,
    TrackerEntityDescription,
)
from homeassistant.const import STATE_HOME, STATE_NOT_HOME
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import slugify

from .data.const import ONLYCAT_LOCATION_SOURCE_MANUAL

_LOGGER = logging.getLogger(__name__)


def _parse_iso_timestamp(value: object) -> datetime | None:
    """Parse an ISO timestamp from restored state and normalise it to UTC."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import OnlyCatConfigEntry
    from .data.event_store import EventStore
    from .data.pet import Pet


ENTITY_DESCRIPTION = TrackerEntityDescription(
    key="OnlyCat",
    name="Pet Tracker",
    icon="mdi:cat",
    translation_key="onlycat_pet_tracker",
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 Unused function argument: `hass`
    entry: OnlyCatConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the tracker platform."""
    async_add_entities(
        OnlyCatPetTracker(pet=pet, event_store=entry.runtime_data.event_store)
        for pet in entry.runtime_data.event_store.get_pets()
    )


class OnlyCatPetTracker(TrackerEntity, RestoreEntity):
    """OnlyCat Tracker class."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_source_type = SourceType.ROUTER

    def __init__(
        self,
        pet: Pet,
        event_store: EventStore,
    ) -> None:
        """Initialize the sensor class."""
        self.entity_description = ENTITY_DESCRIPTION
        self._attr_raw_data = None
        self.pet: Pet = pet
        self._event_store = event_store
        self.pet_name = pet.label if pet.label is not None else pet.rfid_code
        self._attr_translation_placeholders = {
            "pet_name": self.pet_name,
        }
        self._attr_unique_id = pet.rfid_code + "_tracker"
        self.entity_id = "device_tracker.onlycat_" + slugify(pet.rfid_code)
        self._attr_in_zones = ["zone.home"] if pet.location == STATE_HOME else []
        self._attr_last_seen = pet.last_seen

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None] | None:
        """Return device specific attributes, so last_seen survives restarts."""
        if self._attr_last_seen is None:
            return None
        return {
            "last_seen": self._attr_last_seen.isoformat(),
            "location_source": self.pet.location_source,
            "location_updated_at": (
                self.pet.location_updated_at.isoformat()
                if self.pet.location_updated_at is not None
                else None
            ),
            "last_action": self.pet.last_action,
            "last_direction": self.pet.last_direction,
            "last_event_id": self.pet.last_event_id,
        }

    async def async_added_to_hass(self) -> None:
        """Subscribe to pet updates and restore a more recent previous location."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._event_store.add_pet_listener(self.pet.rfid_code, self.on_pet_update)
        )
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state not in (
            STATE_HOME,
            STATE_NOT_HOME,
        ):
            return
        restored_last_seen = _parse_iso_timestamp(
            last_state.attributes.get("last_seen")
        )
        if self.pet.last_seen is not None and (
            restored_last_seen is None or restored_last_seen <= self.pet.last_seen
        ):
            return
        self.pet.location = last_state.state
        self.pet.last_seen = restored_last_seen
        restored_source = last_state.attributes.get("location_source")
        if restored_source is not None:
            self.pet.location_source = restored_source
        self.pet.location_updated_at = (
            _parse_iso_timestamp(last_state.attributes.get("location_updated_at"))
            or restored_last_seen
        )
        self.pet.last_seen_event = None
        self.pet.last_seen_summary = None
        self._event_store.add_pet(self.pet)
        await self._event_store.run_pet_listeners(self.pet.rfid_code)

    async def on_pet_update(self, pet: Pet) -> None:
        """Handle updates to the pet data."""
        if pet.rfid_code != self.pet.rfid_code:
            return
        self.pet = pet
        self._attr_in_zones = ["zone.home"] if pet.location == STATE_HOME else []
        self._attr_last_seen = pet.last_seen
        self.async_write_ha_state()

    async def manual_update_location(self, location: str) -> None:
        """Manually override current state of a pets device tracker."""
        if location not in (STATE_HOME, STATE_NOT_HOME):
            _LOGGER.debug("Manual update of location cannot be set to %s", location)
            return
        self.pet.location = location
        self.pet.location_source = ONLYCAT_LOCATION_SOURCE_MANUAL
        self.pet.last_seen = datetime.now(UTC)
        self.pet.location_updated_at = self.pet.last_seen
        self._attr_last_seen = self.pet.last_seen
        self._attr_in_zones = ["zone.home"] if location == STATE_HOME else []
        _LOGGER.debug(
            "Manually updated pet %s location to %s at %s",
            self.pet.rfid_code,
            location,
            self.pet.last_seen,
        )
        self.async_write_ha_state()
        await self._event_store.send_set_pet_location(self.pet, location)
