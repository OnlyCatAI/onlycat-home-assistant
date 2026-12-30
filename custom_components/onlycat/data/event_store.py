"""Manage global store of events per device."""

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.const import STATE_HOME, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.onlycat.api import OnlyCatApiClient
from custom_components.onlycat.data.pet import Pet

from .const import ONLYCAT_LOCATION_INSIDE, ONLYCAT_LOCATION_OUTSIDE
from .event import Event, EventUpdate
from .event_history import EventHistory
from .event_summary import EventSummary

_LOGGER = logging.getLogger(__name__)

ARCHIVE_VERSION = 1
ARCHIVE_SAVE_DELAY = 60


def event_archive(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the storage for the event histories of a config entry."""
    return Store(
        hass,
        ARCHIVE_VERSION,
        f"onlycat.events.{entry_id}",
        serialize_in_event_loop=False,
    )


class EventStore:
    """Store events for each device and manage callbacks."""

    def __init__(
        self,
        api_client: OnlyCatApiClient,
        archive: Store[dict[str, Any]] | None = None,
    ) -> None:
        """Initialize EventStore with given api client."""
        self._archive = archive
        self._event_update_listeners: dict[str, list[Callable]] = {}
        self._event_summary_update_listeners: dict[str, list[Callable]] = {}
        self._pet_update_listeners: dict[str, list[Callable]] = {}
        self._current_events: dict[str, Event] = {}
        self._current_summaries: dict[str, EventSummary] = {}
        self._applied_summaries: dict[str, int] = {}
        self._current_images: dict[str, tuple[int, bytes | None]] = {}
        self._histories: dict[str, EventHistory] = {}
        self._pets: dict[str, Pet] = {}
        self._api_client: OnlyCatApiClient = api_client

    def get_history(self, device_id: str) -> EventHistory:
        """Return the event history of a device."""
        if device_id not in self._histories:
            self._histories[device_id] = EventHistory(
                self._api_client, device_id, self._schedule_save
            )
        return self._histories[device_id]

    async def async_starred(self, device_id: str) -> set[int] | None:
        """Return the IDs of the starred events of a device, None if unknown."""
        history = self.get_history(device_id)
        starred = await history.async_starred()
        return starred if history.knows_starred else None

    async def async_restore(self) -> None:
        """Use the events that were stored before the last stop."""
        if self._archive is None:
            return
        for device_id, data in (await self._archive.async_load() or {}).items():
            self.get_history(device_id).restore(data)

    async def async_save(self) -> None:
        """Store the events now."""
        if self._archive is not None and self._histories:
            await self._archive.async_save(self._dump_histories())

    def _schedule_save(self) -> None:
        """Store the events soon."""
        if self._archive is not None:
            self._archive.async_delay_save(self._dump_histories, ARCHIVE_SAVE_DELAY)

    def _dump_histories(self) -> dict[str, Any]:
        """Return the data to store."""
        return {
            device_id: history.dump()
            for device_id, history in list(self._histories.items())
        }

    def mark_histories_stale(self) -> None:
        """Let all histories look for events that were missed."""
        for history in self._histories.values():
            history.mark_stale()

    async def send_get_event_message(
        self,
        device_id: str,
        event_id: int,
        subscribe: bool = True,  # noqa: FBT001,FBT002
    ) -> Any:
        """Send getEvent message to get latest full event."""
        return await self._api_client.send_message(
            "getEvent",
            {
                "deviceId": device_id,
                "eventId": event_id,
                "subscribe": subscribe,
            },
        )

    async def send_get_event_summary(
        self,
        device_id: str,
        event_id: int,
        access_token: str,
        subscribe: bool = True,  # noqa: FBT001,FBT002
    ) -> Any:
        """Send getEventSummary message and subscribe."""
        return await self._api_client.send_message(
            "getEventSummary",
            {
                "deviceId": device_id,
                "eventId": event_id,
                "accessToken": access_token,
                "subscribe": subscribe,
            },
        )

    async def send_set_pet_location(self, pet: Pet, location: str) -> None:
        """Send setRfidLastSeenLocation to every device the pet is known on."""
        api_location = (
            ONLYCAT_LOCATION_INSIDE
            if location == STATE_HOME
            else ONLYCAT_LOCATION_OUTSIDE
        )
        for device_id in pet.device_ids:
            await self._api_client.send_message(
                "setRfidLastSeenLocation",
                {
                    "deviceId": device_id,
                    "rfidCode": pet.rfid_code,
                    "location": api_location,
                },
            )

    async def on_device_event_update(self, data: dict) -> None:
        """Handle deviceEventUpdate messages."""
        await self.send_get_event_message(data["deviceId"], data["eventId"])
        if "body" in data and "accessToken" in data["body"]:
            await self.send_get_event_summary(
                data["deviceId"], data["eventId"], data["body"]["accessToken"]
            )

    async def on_event_update(self, data: dict) -> None:
        """Handle eventUpdate messages."""
        update = EventUpdate.from_api_response(data)
        if not update:
            return
        if self._current_events[update.device_id].frame_count is not None:
            await self.send_get_event_message(
                update.device_id, update.event_id, subscribe=False
            )
        else:
            await self.on_get_event(update.event)

    async def on_get_event(self, data: dict | Event) -> None:
        """Handle replies from getEvent messages."""
        event = Event.from_api_response(data) if isinstance(data, dict) else data
        if not event:
            return
        if event.device_id is not None:
            self.get_history(event.device_id).add_event(event)
        if event.device_id not in self._current_events:
            self._current_events[event.device_id] = event
        if self._current_events[event.device_id].event_id != event.event_id:
            self._current_events[event.device_id] = event
        else:
            self._current_events[event.device_id].update_from(event)
        for rfid_code in event.rfid_codes or []:
            pet = self.get_pet_by_rfid(rfid_code)
            if (
                pet
                and event.timestamp is not None
                and (pet.last_seen is None or pet.last_seen < event.timestamp)
            ):
                pet.last_seen = event.timestamp
                pet.last_seen_event = event
                await self.run_pet_listeners(pet.rfid_code)
        if await self._apply_summary_if_final(event.device_id):
            await self.run_summary_listeners(event.device_id)
        await self.run_event_listeners(event.device_id)

    async def _apply_summary_if_final(self, device_id: str) -> bool:
        """
        Apply the current summary to the pets once it is final.

        Returns whether the summary was applied by this call, so callers can
        notify listeners. Applying is idempotent per event id.
        """
        summary = self._current_summaries.get(device_id)
        if summary is None:
            return False
        event = self._current_events.get(device_id)
        summary.is_final = summary.is_final_for(event)
        if (
            not summary.is_final
            or self._applied_summaries.get(device_id) == summary.event_id
        ):
            return False
        summary_timestamp = (
            event.timestamp if event is not None else None
        ) or summary.timestamp
        changed_pets = set()
        for subevent in summary.subevents:
            if subevent.rfid_code:
                pet = self.get_pet_by_rfid(subevent.rfid_code)
                if (
                    pet.last_event_id is not None
                    and summary.event_id < pet.last_event_id
                ):
                    _LOGGER.debug(
                        "Ignoring older summary %s for pet %s (current %s)",
                        summary.event_id,
                        pet.rfid_code,
                        pet.last_event_id,
                    )
                    continue
                if (
                    summary_timestamp is not None
                    and pet.location_updated_at is not None
                    and summary_timestamp < pet.location_updated_at
                ):
                    _LOGGER.debug(
                        "Ignoring older summary %s for pet %s (server %s, local %s)",
                        summary.event_id,
                        pet.rfid_code,
                        summary_timestamp,
                        pet.location_updated_at,
                    )
                    continue
                pet.last_seen_summary = summary
                pet.last_event_id = summary.event_id
                if (
                    pet.last_seen_event
                    and pet.last_seen_event.event_id == summary.event_id
                    and pet.last_seen_event.timestamp is not None
                ):
                    pet.last_seen = pet.last_seen_event.timestamp
                pet.update_from_subevent(subevent)
                if summary_timestamp is not None:
                    pet.location_updated_at = summary_timestamp
                changed_pets.add(pet.rfid_code)
        self._applied_summaries[device_id] = summary.event_id
        for rfid_code in changed_pets:
            await self.run_pet_listeners(rfid_code)
        return True

    async def on_get_event_summary(self, data: dict) -> None:
        """Handle replies from getEventSummary messages."""
        body = data.get("body", data) if isinstance(data, dict) else None
        if not body or "subevents" not in body:
            _LOGGER.debug("Ignoring event summary update without subevents: %s", data)
            return
        summary = EventSummary.from_api_response(data)
        if not summary:
            return
        self.get_history(summary.device_id).add_summary(summary)
        current = self._current_summaries.get(summary.device_id)
        if current is not None and summary.event_id < current.event_id:
            _LOGGER.debug(
                "Ignoring stale summary %s for device %s (current %s)",
                summary.event_id,
                summary.device_id,
                current.event_id,
            )
            return
        if current is None or current.event_id != summary.event_id:
            self._current_summaries[summary.device_id] = summary
        else:
            current.update_from(summary)
            summary = current
        await self._apply_summary_if_final(summary.device_id)
        await self.run_summary_listeners(summary.device_id)

    async def on_event_summary_update(self, data: dict) -> None:
        """Handle eventSummaryUpdate messages."""
        if "body" not in data:
            _LOGGER.warning("Received event summary update with no body: %s", data)
            return
        await self.on_get_event_summary(data["body"])

    async def on_rfid_last_seen_update(self, data: dict) -> None:
        """Handle rfidLastSeenUpdate messages."""
        if "body" not in data:
            _LOGGER.warning("Received rfid last seen update with no body: %s", data)
            return
        last_seen = data["body"]
        pet = self.get_pet_by_rfid(last_seen["rfidCode"])
        pet.device_ids.add(last_seen["deviceId"])
        pet.update_from_last_seen(last_seen)
        await self.run_pet_listeners(pet.rfid_code)

    def get_current_event(self, device_id: str) -> Event | None:
        """Return the current event for a device, if one has been received."""
        return self._current_events.get(device_id)

    async def run_event_listeners(self, device_id: str) -> None:
        """Call all listeners for a given device."""
        if device_id not in self._event_update_listeners:
            return
        event = self._current_events.get(device_id, None)
        if event is not None:
            for callback in list(self._event_update_listeners[device_id]):
                await callback(event)

    async def run_summary_listeners(self, device_id: str) -> None:
        """Call all event summary listeners for a given device."""
        if device_id not in self._event_summary_update_listeners:
            return
        summary = self._current_summaries.get(device_id, None)
        if summary is not None:
            for callback in list(self._event_summary_update_listeners[device_id]):
                await callback(summary)

    async def run_pet_listeners(self, rfid_code: str) -> None:
        """Call all pet listeners for a given RFID code."""
        if rfid_code not in self._pet_update_listeners:
            return
        pet = self.get_pet_by_rfid(rfid_code)
        if pet is not None:
            for callback in list(self._pet_update_listeners[rfid_code]):
                await callback(pet)

    def add_event_listener(
        self, device_id: str, callback: Callable
    ) -> Callable[[], None]:
        """Add function to a devices listener list, return function to remove it."""
        return _add_listener(self._event_update_listeners, device_id, callback)

    def add_event_summary_listener(
        self, device_id: str, callback: Callable
    ) -> Callable[[], None]:
        """Add function to a devices event summary listener list, return remover."""
        return _add_listener(self._event_summary_update_listeners, device_id, callback)

    def add_pet_listener(
        self, rfid_code: str, callback: Callable
    ) -> Callable[[], None]:
        """Add function to a pets listener list, return function to remove it."""
        return _add_listener(self._pet_update_listeners, rfid_code, callback)

    def get_current_image(self, device_id: str) -> tuple[int | None, bytes | None]:
        """Return cached image for given device."""
        return self._current_images.get(device_id, (None, None))

    def set_current_image(self, device_id: str, image: bytes, event_id: int) -> None:
        """Cache image for given device."""
        self._current_images[device_id] = (event_id, image)

    def get_pet_by_rfid(self, rfid_code: str) -> Pet:
        """Return pet with given RFID code, or None if not found."""
        pet = self._pets.get(rfid_code, None)
        if pet is None:
            self.add_pet(
                Pet(rfid_code=rfid_code, location=STATE_UNKNOWN, last_seen=None)
            )
            pet = self._pets[rfid_code]
        return pet

    def add_pet(self, pet: Pet) -> None:
        """Add pet to store."""
        self._pets[pet.rfid_code] = pet

    def get_pets(self) -> list[Pet]:
        """Return list of all pets in store."""
        return list(self._pets.values())


def _add_listener(
    listeners: dict[str, list[Callable]], key: str, callback: Callable
) -> Callable[[], None]:
    """Register callback under key and return a function that removes it again."""
    key_listeners = listeners.setdefault(key, [])
    key_listeners.append(callback)

    def remove_listener() -> None:
        if callback in key_listeners:
            key_listeners.remove(callback)

    return remove_listener
