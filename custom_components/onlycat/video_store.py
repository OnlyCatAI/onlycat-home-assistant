"""
The played event videos, kept as files in the media folder.

Each video is downloaded once and then played from the disk. The files are
normal media: they can be used, copied and deleted under "My media". A deleted
one is downloaded again when it is played.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant

    from .data.event import Event

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 30
FOLDER = "OnlyCat"
DEFAULT_LIMIT_MB = 500
KEEP_UNUSED = timedelta(days=30)
CLEANUP_INTERVAL = timedelta(days=1)
MEGABYTE = 1024 * 1024
MAX_VIDEO_SIZE = 100 * MEGABYTE
CHUNK_SIZE = 64 * 1024
MAX_NAME_LENGTH = 60


def _video_index(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, dict[str, Any]]]:
    """Return the storage for the list of videos of a config entry."""
    return Store(hass, STORAGE_VERSION, f"onlycat.videos.{entry_id}")


async def async_remove_video_index(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the videos of a config entry. The files stay in the media folder."""
    await _video_index(hass, entry_id).async_remove()


def file_name(event: Event, visitors: list[str]) -> str:
    """Return the file name of the video of an event."""
    parts = []
    if event.timestamp:
        parts.append(dt_util.as_local(event.timestamp).strftime("%Y-%m-%d %H-%M-%S"))
    # The names come from the app: only keep what is safe in a file name
    names = " ".join(re.sub(r"[^\w -]", "", name) for name in visitors)
    if names := " ".join(names.split())[:MAX_NAME_LENGTH].strip():
        parts.append(names)
    parts.append(f"({int(event.event_id)}).mp4")
    return " ".join(parts)


def _write(path: Path, content: bytes) -> None:
    """Write a file, which only gets its name when it is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # The media browser does not show names that start with a dot
    part = path.with_name(f".{path.name}.part")
    try:
        part.write_bytes(content)
        part.replace(path)
    except OSError:
        with suppress(OSError):
            part.unlink(missing_ok=True)
        raise


class VideoStore:
    """The stored videos of a config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str, limit_mb: float) -> None:
        """Initialize the store. A limit of 0 switches it off."""
        self._hass = hass
        self._index = _video_index(hass, entry_id)
        self._limit = int(limit_mb * MEGABYTE)
        self._videos: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._cleanup_lock = asyncio.Lock()
        media_dirs: dict[str, str] = hass.config.media_dirs
        root = media_dirs.get("local") or next(iter(media_dirs.values()), None)
        self._folder = Path(root) / FOLDER if root else None

    @property
    def is_enabled(self) -> bool:
        """Return whether videos are stored."""
        return self._limit > 0 and self._folder is not None

    async def async_restore(self) -> None:
        """Read the list of stored videos."""
        self._videos = await self._index.async_load() or {}

    async def async_save(self) -> None:
        """Write the list of stored videos now."""
        if self._folder is not None:
            await self._index.async_save(self._videos)

    async def async_get(self, device_id: str, event_id: int) -> Path | None:
        """Return the file of a video, if it is stored."""
        key = f"{device_id}/{event_id}"
        if not self.is_enabled or (video := self._videos.get(key)) is None:
            return None
        path = self._folder / video["file"]
        if not await self._hass.async_add_executor_job(path.is_file):
            # It was deleted in the media browser
            self._videos.pop(key, None)
            self._changed()
            return None
        video["used"] = dt_util.utcnow().isoformat()
        self._changed()
        return path

    async def async_download(
        self, url: str, device_id: str, event: Event, visitors: list[str]
    ) -> Path | None:
        """
        Return the file of a video, and download it if needed.

        Returns None if it cannot be stored. Several requests for the same video
        share one download.
        """
        if not self.is_enabled:
            return None
        key = f"{device_id}/{event.event_id}"
        lock = self._locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                return await self._async_download(key, url, device_id, event, visitors)
        finally:
            if not lock.locked():
                self._locks.pop(key, None)

    async def _async_download(
        self, key: str, url: str, device_id: str, event: Event, visitors: list[str]
    ) -> Path | None:
        """Download a video, unless another request has done so."""
        if (path := await self.async_get(device_id, event.event_id)) is not None:
            return path
        if (content := await self._async_request(url)) is None:
            return None
        name = file_name(event, visitors)
        if any(video["file"] == name for video in self._videos.values()):
            name = f"{device_id} {name}"
        path = self._folder / name
        try:
            await self._hass.async_add_executor_job(_write, path, content)
        except OSError as err:
            _LOGGER.warning("Cannot store an OnlyCat video: %s", err)
            return None
        self._videos[key] = {
            "file": name,
            "size": len(content),
            "used": dt_util.utcnow().isoformat(),
        }
        self._changed()
        return path

    async def _async_request(self, url: str) -> bytes | None:
        """Download a complete video."""
        content = bytearray()
        try:
            async with async_get_clientsession(self._hass).get(
                url, timeout=aiohttp.ClientTimeout(sock_connect=10, sock_read=60)
            ) as response:
                if response.status != HTTPStatus.OK:
                    return None
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    content += chunk
                    if len(content) > min(MAX_VIDEO_SIZE, self._limit):
                        return None
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Error downloading an OnlyCat video: %s", err)
            return None
        return bytes(content) or None

    async def async_cleanup(
        self, get_starred: Callable[[str], Awaitable[set[int] | None]]
    ) -> None:
        """
        Delete videos that were not played for long, and those above the limit.

        Starred videos are kept as long as they fit into the limit. If the stars
        of a flap are not known, its unused videos are kept, too. Only files that
        were stored here are deleted.
        """
        if self._folder is None:
            return
        async with self._cleanup_lock:
            oldest_first = sorted(self._videos, key=lambda k: self._videos[k]["used"])
            size = sum(video["size"] for video in self._videos.values())
            unused_since = dt_util.utcnow() - KEEP_UNUSED
            unused = {
                key
                for key in oldest_first
                if datetime.fromisoformat(self._videos[key]["used"]) < unused_since
            }
            if not unused and size <= self._limit:
                return
            starred: dict[str, set[int] | None] = {}
            for device_id in {key.partition("/")[0] for key in oldest_first}:
                starred[device_id] = await get_starred(device_id)

            def is_starred(key: str) -> bool | None:
                """Return whether a video is starred, None if this is unknown."""
                device_id, _, event_id = key.partition("/")
                stars = starred[device_id]
                return None if stars is None else int(event_id) in stars

            delete = {key for key in unused if is_starred(key) is False}
            size -= sum(self._videos[key]["size"] for key in delete)
            # The newest one may be playing at the moment
            candidates = oldest_first[:-1] if self.is_enabled else oldest_first
            for key in sorted(candidates, key=lambda key: is_starred(key) is True):
                if size <= self._limit:
                    break
                if key not in delete:
                    delete.add(key)
                    size -= self._videos[key]["size"]
            await self._async_delete(delete)

    async def _async_delete(self, keys: set[str]) -> None:
        """Delete stored videos."""
        for key in keys:
            path = self._folder / self._videos[key]["file"]
            try:
                await self._hass.async_add_executor_job(path.unlink, True)  # noqa: FBT003
            except OSError as err:
                _LOGGER.debug("Cannot delete %s: %s", path, err)
                continue
            self._videos.pop(key, None)
        self._changed()

    def _changed(self) -> None:
        """Save the list of videos soon."""
        self._index.async_delay_save(lambda: self._videos, SAVE_DELAY)
