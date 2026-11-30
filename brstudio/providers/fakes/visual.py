"""Fake images and video: real PNG stills and 1080p30 test-pattern clips, $0, no licence."""

from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.providers.fakes.common import fake_request_hash, free_receipt
from brstudio.providers.fakes.media import VIDEO_FPS, VIDEO_SIZE, MediaMaker, clip_frames


class FakeImage:
    """A solid still whose colour comes from the request, so different shots look different."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[ImageRequest] = []

    async def generate(self, request: ImageRequest) -> GeneratedMedia:
        """A PNG of the requested size."""
        self.requests.append(request)
        color = f"0x{fake_request_hash(request)[:6]}"
        media = await self._maker.still(request.width, request.height, color)
        return GeneratedMedia(
            media.path,
            media.sha256,
            free_receipt(request),
            None,
            width=request.width,
            height=request.height,
        )


class FakeVideo:
    """A 1920x1080, 30 fps test-pattern clip, rounded up to whole frames. Ignores the keyframe."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[VideoRequest] = []

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        """A video lasting `request.duration_s`."""
        self.requests.append(request)
        media = await self._maker.clip(request.duration_s)
        width, height = VIDEO_SIZE
        duration = round(clip_frames(request.duration_s) / VIDEO_FPS, 6)
        return GeneratedMedia(
            media.path,
            media.sha256,
            free_receipt(request),
            None,
            duration_s=duration,
            width=width,
            height=height,
        )
