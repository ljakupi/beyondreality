"""What the Higgsfield live smoke tests ask for, shared with the tests that replay them."""

from pathlib import Path
from typing import Final

from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo

QUOTES_CASSETTE: Final = "estimates.yaml"
GENERATE_CASSETTE: Final = "still_and_clip.yaml"
# The reference-image and end-frame smoke (#138).
REFERENCE_QUOTES_CASSETTE: Final = "reference_estimates.yaml"
REFERENCE_CASSETTE: Final = "reference_still_and_end_frame_clip.yaml"
# A 640x360 deep-blue PNG, committed so a replay uploads exactly the recorded bytes. The
# reference-image model wants at least 300 pixels a side, and as the clip's end frame it's 16:9
# like the clip's first frame.
REFERENCE_IMAGE: Final = Path(__file__).parents[2] / "fixtures" / "media" / "reference_640x360.png"
REFERENCE_PROMPT: Final = (
    "A lone observatory on a mountain ridge at night, its sky the deep blue of @image_1, "
    "editorial illustration."
)
END_FRAME_PROMPT: Final = "The dome turns slowly as the night sky deepens to the final blue."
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


async def reference_still_and_end_frame_clip(
    images: HiggsfieldImage, videos: HiggsfieldVideo, production_id: int
) -> tuple[GeneratedMedia, GeneratedMedia]:
    """A 1280x720 still guided by the reference image, then a short clip from it that ends on
    the reference image (the shipped clip model takes an end frame)."""
    still = await images.generate(
        ImageRequest(
            "higgsfield_image_references",
            REFERENCE_PROMPT,
            WIDTH,
            HEIGHT,
            None,
            production_id,
            references=(REFERENCE_IMAGE,),
        )
    )
    clip = await videos.generate(
        VideoRequest(
            "higgsfield_video",
            END_FRAME_PROMPT,
            CLIP_SECONDS,
            still.path,
            None,
            production_id,
            end_frame=REFERENCE_IMAGE,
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
