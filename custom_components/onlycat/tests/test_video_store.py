"""Tests of the stored videos."""

import asyncio
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import web

from custom_components.onlycat.api import OnlyCatApiClientCommunicationError
from custom_components.onlycat.data.device import Device
from custom_components.onlycat.data.event import Event
from custom_components.onlycat.data.event_store import EventStore
from custom_components.onlycat.data.pet import Pet
from custom_components.onlycat.media_source import OnlyCatVideoView, _async_check_video
from custom_components.onlycat.video_store import (
    KEEP_UNUSED,
    MEGABYTE,
    VideoStore,
    file_name,
)

DEVICE_ID = "OC-00000000001"
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


class FakeGateway:
    """The gateway, which counts the downloads."""

    def __init__(self) -> None:
        """Initialize a video of a quarter megabyte."""
        self.status = 200
        self.body = b"v" * (MEGABYTE // 4)
        self.downloads = 0
        self.content = self

    def get(self, *_: object, **__: object) -> Self:
        """Start a download."""
        self.downloads += 1
        return self

    async def iter_chunked(self, size: int) -> Any:
        """Yield the body in chunks."""
        for start in range(0, len(self.body), size):
            await asyncio.sleep(0)
            yield self.body[start : start + size]

    async def __aenter__(self) -> Self:
        """Enter the request context."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Leave the request context."""


@pytest.fixture
def gateway() -> Generator[FakeGateway]:
    """Replace the gateway."""
    fake = FakeGateway()
    with patch(
        "custom_components.onlycat.video_store.async_get_clientsession",
        return_value=fake,
    ):
        yield fake


@pytest.fixture
def clock() -> Generator[MagicMock]:
    """Control the time."""
    with patch(
        "custom_components.onlycat.video_store.dt_util.utcnow", return_value=NOW
    ) as mock:
        yield mock


def make_store(
    tmp_path: Path, limit_mb: float = 1, videos: dict[str, Any] | None = None
) -> VideoStore:
    """Return a store in a temporary media folder."""
    hass = MagicMock()
    hass.config.media_dirs = {"local": str(tmp_path)}

    async def run(job: Any, *args: Any) -> Any:
        return job(*args)

    hass.async_add_executor_job = run
    index = MagicMock(async_save=AsyncMock(), async_load=AsyncMock(return_value=videos))
    with patch(
        "custom_components.onlycat.video_store._video_index", return_value=index
    ):
        store = VideoStore(hass, "entry", limit_mb)
    store.saved = index.async_save
    return store


def make_event(number: int) -> Event:
    """Return an event."""
    return Event(device_id=DEVICE_ID, event_id=number, timestamp=NOW)


async def download(store: VideoStore, number: int) -> Path | None:
    """Play the video of an event."""
    return await store.async_download("url", DEVICE_ID, make_event(number), ["Mia"])


def files(tmp_path: Path) -> set[str]:
    """Return the names of everything in the media folder."""
    return {path.name for path in tmp_path.rglob("*")}


def numbers(tmp_path: Path) -> set[int]:
    """Return the event IDs of the files in the media folder."""
    return {
        int(path.stem.rpartition("(")[2].rstrip(")"))
        for path in (tmp_path / "OnlyCat").iterdir()
        if path.suffix == ".mp4" and "(" in path.stem
    }


@pytest.mark.asyncio
async def test_video_is_downloaded_once(tmp_path: Path, gateway: FakeGateway) -> None:
    """Simultaneous and later requests use the same file."""
    store = make_store(tmp_path)
    first, second = await asyncio.gather(download(store, 1), download(store, 1))
    assert first == second == await download(store, 1)
    assert first.read_bytes() == gateway.body
    assert gateway.downloads == 1
    assert [path.name for path in first.parent.iterdir()] == [first.name]


@pytest.mark.asyncio
async def test_file_deleted_by_the_user_is_downloaded_again(
    tmp_path: Path, gateway: FakeGateway
) -> None:
    """Deleting a file in the media browser causes no error."""
    store = make_store(tmp_path)
    path = await download(store, 1)
    path.unlink()
    assert await store.async_get(DEVICE_ID, 1) is None
    assert (await download(store, 1)).is_file()
    assert gateway.downloads == len(["first", "again"])


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["status", "size", "off", "folder"])
async def test_nothing_is_stored_on_a_problem(
    tmp_path: Path, gateway: FakeGateway, problem: str
) -> None:
    """The video is passed through then, and no partial file is left."""
    store = make_store(tmp_path, 0 if problem == "off" else 1)
    if problem == "status":
        gateway.status = 403
    elif problem == "size":
        gateway.body = b"v" * (MEGABYTE + 1)
    elif problem == "folder":
        (tmp_path / "OnlyCat").write_text("not a folder")
    assert await download(store, 1) is None
    assert files(tmp_path) <= {"OnlyCat"}


@pytest.mark.parametrize(
    "name", ["../../etc/passwd", "a/b\\c", "..", ".hidden", "x\0y", "n" * 300]
)
def test_file_name_stays_in_the_folder(name: str) -> None:
    """A pet name from the app cannot lead out of the folder."""
    result = file_name(make_event(1), [name])
    assert Path(result).name == result
    assert "\\" not in result
    assert "\0" not in result
    assert result.endswith("(1).mp4")
    assert result.startswith("2026-12-30")
    assert len(result) < len("n" * 100)


@pytest.mark.asyncio
@pytest.mark.usefixtures("gateway")
async def test_unused_videos_are_deleted_after_a_month(
    tmp_path: Path, clock: MagicMock
) -> None:
    """Starred videos, played ones and files of the user are kept."""
    store = make_store(tmp_path)
    for number in (1, 2, 3):
        await download(store, number)
    (tmp_path / "OnlyCat" / "mine.mp4").write_bytes(b"mine")
    clock.return_value = NOW + KEEP_UNUSED - timedelta(days=1)
    await store.async_get(DEVICE_ID, 3)
    clock.return_value = NOW + KEEP_UNUSED + timedelta(days=1)

    await store.async_cleanup(AsyncMock(return_value=None))
    assert numbers(tmp_path) == {1, 2, 3}
    await store.async_cleanup(AsyncMock(return_value={2}))
    assert numbers(tmp_path) == {2, 3}
    assert (tmp_path / "OnlyCat" / "mine.mp4").is_file()


@pytest.mark.asyncio
@pytest.mark.usefixtures("gateway")
async def test_size_limit(tmp_path: Path, clock: MagicMock) -> None:
    """The oldest videos go first, starred ones last, and never the newest."""
    store = make_store(tmp_path)
    for number in range(1, 7):
        clock.return_value = NOW + timedelta(minutes=number)
        await download(store, number)
    get_starred = AsyncMock(return_value={1, 2, 3})
    await store.async_cleanup(get_starred)
    assert numbers(tmp_path) == {1, 2, 3, 6}

    get_starred.reset_mock()
    await store.async_cleanup(get_starred)
    get_starred.assert_not_awaited()

    for number in (7, 8):
        clock.return_value = NOW + timedelta(minutes=number)
        await download(store, number)
    await store.async_cleanup(AsyncMock(return_value=set(range(1, 9))))
    assert numbers(tmp_path) == {3, 6, 7, 8}


@pytest.mark.asyncio
@pytest.mark.usefixtures("gateway")
async def test_switched_off_storage_is_emptied(tmp_path: Path) -> None:
    """A limit of 0 deletes the stored files, but not those of the user."""
    store = make_store(tmp_path)
    await download(store, 1)
    (tmp_path / "OnlyCat" / "mine.mp4").write_bytes(b"mine")
    await store.async_save()
    off = make_store(tmp_path, 0, store.saved.await_args.args[0])
    await off.async_restore()
    await off.async_cleanup(AsyncMock(return_value={1}))
    assert files(tmp_path) == {"OnlyCat", "mine.mp4"}


@pytest.mark.asyncio
async def test_stored_video_plays_offline(tmp_path: Path, gateway: FakeGateway) -> None:
    """The view answers with the file, without asking OnlyCat again."""
    client = MagicMock()
    client.send_message = AsyncMock(
        return_value={
            "deviceId": DEVICE_ID,
            "eventId": 2,
            "timestamp": NOW.isoformat(),
            "frameCount": 40,
            "accessToken": "token",
            "rfidCodes": ["123"],
        }
    )
    entry = MagicMock()
    data = entry.runtime_data
    data.client = client
    data.event_store = EventStore(client)
    data.event_store.add_pet(
        Pet(rfid_code="123", location="home", last_seen=None, label="Mia")
    )
    data.video_store = make_store(tmp_path)
    data.devices = [Device(device_id=DEVICE_ID, description="Back door")]
    entry.async_create_background_task = lambda _hass, job, _name: job.close()
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_loaded_entries.return_value = [entry]

    response = await OnlyCatVideoView(hass).get(MagicMock(), DEVICE_ID, "2")
    assert isinstance(response, web.FileResponse)
    assert [p.name[-11:] for p in (tmp_path / "OnlyCat").iterdir()] == ["Mia (2).mp4"]

    client.send_message.side_effect = OnlyCatApiClientCommunicationError
    hass.data.clear()
    await _async_check_video(hass, DEVICE_ID, 2)
    response = await OnlyCatVideoView(hass).get(MagicMock(), DEVICE_ID, "2")
    assert isinstance(response, web.FileResponse)
    assert gateway.downloads == 1
