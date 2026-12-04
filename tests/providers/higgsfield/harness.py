"""The Higgsfield adapters on an in-memory ledger, a temp cache, a fake clock, probe and key."""

import base64
import json
import random
from decimal import Decimal
from pathlib import Path

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import MediaProbeError, MediaToolMissingError
from brstudio.providers.cache import ResponseCache
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import MediaInfo, MediaProbe
from brstudio.providers.retry import RetryingSender, RetryPolicy
from tests.fakes.call_ledger import InMemoryCallLedger, Row
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import cassette_vcr

PRODUCTION = 3
KEY_ID = "hf-test-id"
KEY_SECRET = "hf-test-secret-not-real"
TEST_KEY = f"{KEY_ID}:{KEY_SECRET}"
VCR = cassette_vcr("higgsfield", serializer="yaml")
# The test registry's models: the earlier choices (ADR 0016), which the tests keep working so a
# switch back is a models.yaml edit. The shipped models are tested in test_shipped_models.py.
IMAGE_ENDPOINT = "higgsfield-ai/soul/v2/standard"
VIDEO_ENDPOINT = "kling-video/v3.0/std/image-to-video"
# Stand-ins for the reference-image and end-frame models (#138): the bodies come from the
# registry's `request_format`, not the endpoint, so the tests needn't name the shipped ids.
REFERENCE_ENDPOINT = "example/reference-image/edit"
END_FRAME_ENDPOINT = "example/kling-like/image-to-video"
SEEDANCE_ENDPOINT = "example/seedance-like/image-to-video"
REQUEST_ID = "d7e6c0f3-6699-4f6c-bb45-2ad7fd9158ff"  # from Higgsfield's docs examples
STATUS_URL = f"https://api.higgsfield.ai/requests/{REQUEST_ID}/status"
IMAGE_URL = "https://cdn.example.com/image-1.jpg"
VIDEO_URL = "https://cdn.example.com/video.mp4"
UPLOAD_URL = "https://storage.example.com/presigned-upload-url"
PUBLIC_URL = "https://cdn.example.com/input/example.png"
# The smallest valid PNG (1x1), as a keyframe file.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
IMAGE_BYTES = b"downloaded still bytes"
VIDEO_BYTES = b"downloaded clip bytes"
STILL = MediaInfo(1920, 1080, None)
CLIP = MediaInfo(1280, 720, 5.041667)

_SOURCE = "https://higgsfield.ai/blog/higgsfield-api"
REGISTRY = ModelRegistry.model_validate_json(
    json.dumps(
        {
            "models": {
                "higgsfield_image": {
                    "provider": "higgsfield",
                    "model_id": IMAGE_ENDPOINT,
                    "request_format": "soul",
                    "billing": "metered",
                    "prices": {"image": "0.0032"},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "higgsfield_video": {
                    "provider": "higgsfield",
                    "model_id": VIDEO_ENDPOINT,
                    "request_format": "kling_sound",
                    "billing": "metered",
                    "prices": {"video_second": "0.112"},
                    "limits": {"min_clip_s": 3, "max_clip_s": 15, "max_chars": 2500},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "reference_image": {
                    "provider": "higgsfield",
                    "model_id": REFERENCE_ENDPOINT,
                    "request_format": "reference_image",
                    "billing": "metered",
                    "prices": {"image": "0.063"},
                    "limits": {"max_images": 3},
                    "priced_at": "2026-12-04",
                    "source": _SOURCE,
                },
                "kling_resolution_video": {
                    "provider": "higgsfield",
                    "model_id": END_FRAME_ENDPOINT,
                    "request_format": "kling_resolution",
                    "billing": "metered",
                    "prices": {"video_second": "0.1879"},
                    "limits": {"min_clip_s": 3, "max_clip_s": 30},
                    "priced_at": "2026-12-04",
                    "source": _SOURCE,
                },
                "seedance_video": {
                    "provider": "higgsfield",
                    "model_id": SEEDANCE_ENDPOINT,
                    "request_format": "seedance",
                    "billing": "metered",
                    "prices": {"video_second": "0.6518"},
                    "limits": {"min_clip_s": 4, "max_clip_s": 30},
                    "priced_at": "2026-12-04",
                    "source": _SOURCE,
                },
                "video_without_a_second_price": {
                    "provider": "higgsfield",
                    "model_id": VIDEO_ENDPOINT,
                    "request_format": "kling_sound",
                    "billing": "metered",
                    "prices": {"image": "0.01"},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "image_without_a_format": {
                    "provider": "higgsfield",
                    "model_id": IMAGE_ENDPOINT,
                    "billing": "metered",
                    "prices": {"image": "0.0032"},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "video_without_a_format": {
                    "provider": "higgsfield",
                    "model_id": VIDEO_ENDPOINT,
                    "billing": "metered",
                    "prices": {"video_second": "0.112"},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "openai_text": {
                    "provider": "openai",
                    "model_id": "gpt-x",
                    "billing": "metered",
                    "prices": {"input_mtok": "8", "output_mtok": "40"},
                    "priced_at": "2026-12-01",
                    "source": "https://example.org/pricing",
                },
            }
        }
    )
)


def accepted() -> httpx.Response:
    """Higgsfield's answer to a submit, from its docs."""
    return httpx.Response(
        200,
        json={
            "status": "queued",
            "request_id": REQUEST_ID,
            "status_url": STATUS_URL,
            "cancel_url": f"https://api.higgsfield.ai/requests/{REQUEST_ID}/cancel",
            "expires_after": 604800,
        },
    )


def status(state: str, **extra: object) -> httpx.Response:
    """A status poll's answer."""
    return httpx.Response(200, json={"status": state, "request_id": REQUEST_ID, **extra})


def image_done() -> httpx.Response:
    return status("completed", images=[{"url": IMAGE_URL}])


def video_done() -> httpx.Response:
    return status("completed", video={"url": VIDEO_URL})


def upload_slot(public_url: str = PUBLIC_URL) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "public_url": public_url,
            "upload_url": UPLOAD_URL,
            "content_type": "image/png",
            "upload_headers": {"Content-Type": "image/png", "x-amz-tagging": "retention=temporary"},
        },
    )


def file(data: bytes) -> httpx.Response:
    return httpx.Response(200, content=data)


class Vendor:
    """A MockTransport handler answering each request with the next scripted response, or
    raising the next scripted exception (a dropped connection)."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def urls(self) -> list[str]:
        return [f"{r.method} {r.url}" for r in self.requests]


class FakeProbe:
    """A MediaProbe that answers `info` for every file and records which it was asked about."""

    def __init__(self, info: MediaInfo) -> None:
        self.info = info
        self.paths: list[Path] = []

    async def probe(self, path: Path) -> MediaInfo:
        self.paths.append(path)
        return self.info


class UnreadableProbe:
    """A MediaProbe for a download that isn't media."""

    async def probe(self, path: Path) -> MediaInfo:
        raise MediaProbeError(f"ffprobe couldn't read {path}: no picture in it")


class MissingProbe:
    """A MediaProbe on a machine without FFprobe."""

    async def probe(self, path: Path) -> MediaInfo:
        raise MediaToolMissingError("ffprobe not found; install FFmpeg (see docs/setup.md)")


class Harness:
    """Builds either adapter on shared fakes, so tests can look at the ledger and cache."""

    def __init__(self, tmp_path: Path, keyring: InMemoryKeyring, *, budget: str = "20") -> None:
        self.tmp_path = tmp_path
        self.clock = FakeClock()
        self.ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(budget)})
        self.cache = ResponseCache(tmp_path / "_cache")
        self.secrets = SecretStore(keyring)
        self.secrets.store(SecretName.HIGGSFIELD, Secret(TEST_KEY))
        self.pipeline = CallPipeline(cache=self.cache, ledger=self.ledger, clock=self.clock)
        self.config = HiggsfieldConfig(registry=REGISTRY)
        self.settings = Settings(offline=False, _env_file=None)
        self.keyframe = tmp_path / "keyframe.png"
        self.keyframe.write_bytes(PNG_1X1)

    def sender(self, transport: httpx.AsyncBaseTransport | None) -> RetryingSender:
        return RetryingSender(
            httpx.AsyncClient(transport=transport),
            provider=Provider.HIGGSFIELD,
            clock=self.clock,
            policy=RetryPolicy(max_attempts=3),
            rng=random.Random(1),
        )

    def image(
        self, transport: httpx.AsyncBaseTransport | None = None, probe: MediaProbe | None = None
    ) -> HiggsfieldImage:
        return HiggsfieldImage(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            cache=self.cache,
            config=self.config,
            probe=probe or FakeProbe(STILL),
        )

    def video(
        self, transport: httpx.AsyncBaseTransport | None = None, probe: MediaProbe | None = None
    ) -> HiggsfieldVideo:
        return HiggsfieldVideo(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            cache=self.cache,
            config=self.config,
            probe=probe or FakeProbe(CLIP),
        )

    def only_row(self) -> Row:
        [row] = self.ledger.rows.values()
        return row

    def cache_is_empty(self) -> bool:
        return not any((self.cache.root / "responses").rglob("*.json"))
