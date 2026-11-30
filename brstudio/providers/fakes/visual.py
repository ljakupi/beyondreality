"""Fake images and video: real PNG stills and 1080p30 test-pattern clips, $0, no licence."""

from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.providers.fakes.common import fake_request_hash, free_receipt
from brstudio.providers.fakes.media import VIDEO_SIZE, MediaMaker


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
    """A 1920x1080, 30 fps test-pattern clip of the requested length. The keyframe is ignored."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[VideoRequest] = []

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        """A video lasting `request.duration_s`."""
        self.requests.append(request)
        media = await self._maker.clip(request.duration_s)
        width, height = VIDEO_SIZE
        return GeneratedMedia(
            media.path,
            media.sha256,
            free_receipt(request),
            None,
            duration_s=request.duration_s,
            width=width,
            height=height,
        )
