"""What the Higgsfield live smoke test asks for, shared with the test that replays it."""

from typing import Final

QUOTES_CASSETTE: Final = "estimates.yaml"
GENERATE_CASSETTE: Final = "still_and_clip.yaml"
IMAGE_PROMPT: Final = (
    "A lone observatory on a mountain ridge under a starry sky, editorial photograph."
)
VIDEO_PROMPT: Final = "A slow push-in towards the observatory as the stars wheel overhead."
WIDTH: Final = 1280
HEIGHT: Final = 720
CLIP_SECONDS: Final = 3
