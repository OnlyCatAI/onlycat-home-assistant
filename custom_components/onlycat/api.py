"""OnlyCat API Client."""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Any

import aiohttp
import socketio
import socketio.exceptions

from .const import ONLYCAT_API_STATUS_CODES

if TYPE_CHECKING:
    from collections.abc import Callable

    from .data import OnlyCatData

_LOGGER = logging.getLogger(__name__)

ONLYCAT_URL = "https://gateway.onlycat.com"


class OnlyCatApiClientError(Exception):
    """Exception to indicate a general API error."""


class OnlyCatApiClientCommunicationError(
    OnlyCatApiClientError,
):
    """Exception to indicate a communication error."""


class OnlyCatApiClientAuthenticationError(
    OnlyCatApiClientError,
):
    """Exception to indicate an authentication error."""


class OnlyCatApiClient:
    """Only Cat API Client."""

    def __init__(
        self,
        api_key: str,
        session: aiohttp.ClientSession,
        data: OnlyCatData | None = None,
        socket: socketio.AsyncClient | None = None,
    ) -> None:
        """Sample API Client."""
        self._api_key = api_key
        self._data = data
        self._session = session
        self._listeners = defaultdict(list)
        self._socket = socket or socketio.AsyncClient(
            http_session=self._session,
            reconnection=True,
            reconnection_attempts=0,
            reconnection_delay=10,
            reconnection_delay_max=10,
            ssl_verify=True,
        )
        self._socket.on("*", self.handle_event)
        self._socket.on("connect", self.on_socket_connect)
        self.add_event_listener("connect", self.on_connected)

    async def connect(self) -> None:
        """Connect to wesocket client."""
        if self._socket.connected:
            return
        _LOGGER.debug("Connecting to API")

        try:
            await self._socket.connect(
                ONLYCAT_URL,
                transports=["websocket"],
                namespaces="/",
                headers={"platform": "home-assistant", "device": "onlycat-hass"},
                auth={"token": self._api_key},
            )
        except (
            socketio.exceptions.ConnectionError,
            aiohttp.ClientError,
            TimeoutError,
        ) as exception:
            raise OnlyCatApiClientCommunicationError(str(exception)) from exception
        except Exception as exception:
            raise OnlyCatApiClientError from exception

    async def disconnect(self) -> None:
        """Disconnect websocket client."""
        _LOGGER.debug("Disconnecting from API")
        await self._socket.disconnect()
        await self._socket.shutdown()

    def add_event_listener(self, event: str, callback: Any) -> Callable[[], None]:
        """Add an event listener, return a function that removes it again."""
        listeners = self._listeners[event]
        listeners.append(callback)
        _LOGGER.debug(
            "Added event listener for event %s: %s", event, callback.__module__
        )

        def remove_listener() -> None:
            if callback in listeners:
                listeners.remove(callback)

        return remove_listener

    def clear_event_listeners(self) -> None:
        """Clear all event listeners."""
        self._listeners.clear()

    async def handle_event(self, event: str, *args: Any) -> None:
        """Handle an event."""
        _LOGGER.debug("Received event: %s with args: %s", event, args)
        for callback in list(self._listeners[event]):
            try:
                await callback(*args)
            except Exception:
                _LOGGER.exception(
                    "Error while handling event %s with args %s", event, args
                )

    async def send_message(
        self,
        event: str,
        data: any,
        *,
        notify_listeners: bool = True,
    ) -> Any | None:
        """
        Send a message to the API.

        The reply is passed to the listeners of the event, unless
        notify_listeners is False.
        """
        _LOGGER.debug(
            "Sending message to API - Event: %s, Data: %s, Data Type: %s",
            event,
            data,
            type(data),
        )
        try:
            reply = await self._socket.call(event, data)
        except Exception as exception:
            _LOGGER.exception(
                "Error during socket.call for event %s with data %s", event, data
            )
            raise OnlyCatApiClientCommunicationError from exception
        _LOGGER.debug("Received reply for event %s: %s", event, reply)
        if reply is None or not notify_listeners:
            return reply
        for callback in list(self._listeners[event]):
            try:
                await callback(reply)
            except Exception:
                _LOGGER.exception(
                    "Error while handling reply for event %s with data %s: %s",
                    event,
                    data,
                    reply,
                )
        return reply

    async def get_devices(self, *, subscribe: bool) -> list[dict[str, Any]]:
        """Return the account's devices, raise on an invalid key or bad reply."""
        reply = await self.send_message("getDevices", {"subscribe": subscribe})
        if (
            isinstance(reply, dict)
            and reply.get("code") == ONLYCAT_API_STATUS_CODES["UNAUTHORIZED"]
        ):
            msg = "Invalid API key"
            raise OnlyCatApiClientAuthenticationError(msg)
        if not isinstance(reply, list):
            msg = f"Unexpected getDevices response: {reply}"
            raise OnlyCatApiClientCommunicationError(msg)
        return reply

    async def wait(self) -> None:
        """Wait until client is disconnected."""
        await self._socket.wait()

    async def on_socket_connect(self) -> None:
        """Forward the reserved connect event to the connect listeners."""
        await self.handle_event("connect")

    async def on_connected(self) -> None:
        """Handle connected event."""
        _LOGGER.debug("(Re)connected to API")
