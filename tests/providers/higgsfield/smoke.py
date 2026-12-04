"""What the Higgsfield live smoke test asks for, shared with the test that replays it."""

from typing import Final

from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo

QUOTES_CASSETTE: Final = "estimates.yaml"
GENERATE_CASSETTE: Final = "still_and_clip.yaml"
IMAGE_PROMPT: Final = (
    "A lone observatory on a mountain ridge under a starry sky, editorial photograph."
)
VIDEO_PROMPT: Final = "A slow push-in towards the observatory as the stars wheel overhead."
WIDTH: Final = 1280
HEIGHT: Final = 720
CLIP_SECONDS: Final = 3


async def still_and_clip(
    images: HiggsfieldImage, videos: HiggsfieldVideo, production_id: int
) -> tuple[GeneratedMedia, GeneratedMedia]:
    """A 1280x720 still (2k on the shipped model), then a short clip animating it."""
    still = await images.generate(
        ImageRequest("higgsfield_image", IMAGE_PROMPT, WIDTH, HEIGHT, None, production_id)
    )
    clip = await videos.generate(
        VideoRequest(
            "higgsfield_video", VIDEO_PROMPT, CLIP_SECONDS, still.path, None, production_id
        )
    )
    return still, clip


def check(still: GeneratedMedia, clip: GeneratedMedia) -> None:
    """A landscape still, a clip about as long as asked for, under commercial terms."""
    assert still.width is not None
    assert still.height is not None
    assert still.width > still.height
    assert clip.duration_s is not None
    assert clip.duration_s >= CLIP_SECONDS - 0.5
    assert clip.licence is not None
    assert clip.licence.commercial_ok
