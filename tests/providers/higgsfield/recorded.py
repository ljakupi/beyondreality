"""The Higgsfield models a recording was made with, so its replay sends the bodies it holds.

models.yaml can name other models than a recording used (it did after #131, ADR 0027). A replay
puts each recorded model id, with the body format its recorded request shows, into the shipped
registry. `make smoke-live` records again on the shipped models.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

from vcr.serializers import yamlserializer

from brstudio.config.models import ModelRegistry
from brstudio.providers.higgsfield.bodies import (
    ImageFormat,
    VideoFormat,
    image_request,
    video_body,
)

IMAGE_KEY = "higgsfield_image"
VIDEO_KEY = "higgsfield_video"
_API_HOST = "api.higgsfield.ai"
_NOT_MODELS = ("/files/", "/requests/")
_ESTIMATE = "/estimate/"


def recorded_registry(registry: ModelRegistry, cassette: Path) -> ModelRegistry:
    """`registry` with its Higgsfield image and video entries set to the models `cassette` used."""
    swaps = {}
    for endpoint, body in _model_requests(cassette):
        key = VIDEO_KEY if "image_url" in body else IMAGE_KEY
        if key not in swaps:
            update = {"model_id": endpoint, "request_format": _format(key, body)}
            swaps[key] = registry.get(key).model_copy(update=update)
    return registry.model_copy(update={"models": {**registry.models, **swaps}})


def _model_requests(cassette: Path) -> Iterator[tuple[str, dict[str, object]]]:
    """Each request to a Higgsfield model endpoint (a submit or an /estimate), with its body."""
    text = cassette.read_text(encoding="utf-8")
    for interaction in yamlserializer.deserialize(text)["interactions"]:
        request = interaction["request"]
        parts = urlsplit(request["uri"])
        if request["method"] != "POST" or parts.hostname != _API_HOST:
            continue
        if parts.path.startswith(_NOT_MODELS):
            continue
        endpoint = parts.path.removeprefix(_ESTIMATE).lstrip("/")
        yield endpoint, json.loads(request["body"])


def _format(key: str, body: dict[str, object]) -> str:
    """The body format whose fields are the recorded body's (a seed aside)."""
    fields = set(body) - {"seed"}
    if key == VIDEO_KEY:
        for clip in VideoFormat:
            if fields == set(video_body(clip, prompt="p", image_url="u", duration_s=3)):
                return clip.value
    else:
        for still in ImageFormat:
            built, _ = image_request(
                still, endpoint="e", prompt="p", width=1280, height=720, seed=None
            )
            if fields == set(built):
                return still.value
    raise AssertionError(f"no {key} body format sends the recorded fields {sorted(fields)}")
