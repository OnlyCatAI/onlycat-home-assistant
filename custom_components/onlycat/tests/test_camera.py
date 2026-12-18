"""Test of the OnlyCat last activity video camera."""

import io
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Self
from unittest.mock import AsyncMock, MagicMock, patch

import av
import pytest
from homeassistant.components.camera import Camera

from custom_components.onlycat import Device
from custom_components.onlycat.camera import OnlyCatLastVideo
from custom_components.onlycat.data.event import Event

FRAME_COUNT = 5


def make_clip() -> bytes:
    """Return a small MP4 with FRAME_COUNT frames at 10 fps."""
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=10)
        stream.width = 64
        stream.height = 48
        stream.pix_fmt = "yuv420p"
        for index in range(FRAME_COUNT):
            frame = av.VideoFrame(64, 48, "yuv420p")
            frame.pts = index
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return buffer.getvalue()


class FakeResponse:
    """Response of a GET request on the video URL."""

    def __init__(self, status: int, body: bytes) -> None:
        """Set the status and body."""
        self.status = status
        self.content = self
        self._body = body

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        """Yield the body in chunks."""
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]

    async def __aenter__(self) -> Self:
        """Enter the request context."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Leave the request context."""


def make_camera(
    token: str | None = "token",  # noqa: S107
    frame_count: int | None = FRAME_COUNT,
) -> OnlyCatLastVideo:
    """Return a camera whose current event has the given access token."""
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
    camera = OnlyCatLastVideo(
        hass=hass,
        device=Device(device_id="OC-00000000001", description="Test Cat Flap"),
        event_store=MagicMock(),
    )
    camera._current_event = Event(  # noqa: SLF001
        device_id="OC-00000000001",
        event_id=1,
        access_token=token,
        frame_count=frame_count,
    )
    return camera


async def drain(
    _request: object,
    image_cb: Callable[[], Awaitable[bytes | None]],
    _content_type: str,
    interval: float,
) -> tuple[list[bytes], float]:
    """Stand in for the MJPEG response: collect the frames of the callback."""
    frames = []
    while frame := await image_cb():
        frames.append(frame)
    return frames, interval


@pytest.mark.asyncio
async def test_plays_whole_clip_once_at_its_frame_rate() -> None:
    """Every frame of the video is sent as JPEG, then the stream ends."""
    camera = make_camera()
    response = FakeResponse(200, make_clip())
    with (
        patch(
            "custom_components.onlycat.camera.async_get_clientsession"
        ) as get_session,
        patch(
            "custom_components.onlycat.camera.async_get_still_stream",
            side_effect=drain,
        ),
    ):
        get_session.return_value.get.return_value = response
        frames, interval = await camera.handle_async_mjpeg_stream(MagicMock())

    assert len(frames) == FRAME_COUNT
    assert all(frame.startswith(b"\xff\xd8") for frame in frames)
    assert interval == pytest.approx(0.1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token", "status", "body"),
    [
        (None, 200, b""),
        ("token", 500, b"An error occurred during MP4 generation."),
        ("token", 200, b"An error occurred during MP4 generation."),
    ],
)
async def test_falls_back_to_the_preview_without_a_playable_video(
    token: str | None, status: int, body: bytes
) -> None:
    """A missing token, a failing gateway or an unreadable file show the preview."""
    camera = make_camera(token)
    with (
        patch(
            "custom_components.onlycat.camera.async_get_clientsession"
        ) as get_session,
        patch.object(
            Camera, "handle_async_mjpeg_stream", new_callable=AsyncMock
        ) as preview,
    ):
        get_session.return_value.get.return_value = FakeResponse(status, body)
        request = MagicMock()
        await camera.handle_async_mjpeg_stream(request)

    preview.assert_awaited_once_with(request)


@pytest.mark.asyncio
async def test_does_not_request_the_video_of_a_running_event() -> None:
    """The gateway holds the request of a running event, so show the preview."""
    camera = make_camera(frame_count=None)
    with (
        patch(
            "custom_components.onlycat.camera.async_get_clientsession"
        ) as get_session,
        patch.object(
            Camera, "handle_async_mjpeg_stream", new_callable=AsyncMock
        ) as preview,
    ):
        request = MagicMock()
        await camera.handle_async_mjpeg_stream(request)

    get_session.return_value.get.assert_not_called()
    preview.assert_awaited_once_with(request)
