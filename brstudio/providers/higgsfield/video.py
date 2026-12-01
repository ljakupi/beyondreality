"""HiggsfieldVideo: a clip that animates a keyframe, as an async Higgsfield request.

Docs read 2026-12-01 are listed in `wire.py`, `bodies.py`, `costs.py` and `common.py` (terms).
The registry entry's `request_format` picks the body (`bodies.py`). The model makes whole
seconds, so the length asked for is rounded up, checked against the model's
`min_clip_s`/`max_clip_s` and priced per second, all before the pipeline reserves budget; the
edit trims the clip to the cut. Clips are asked for without sound where the endpoint has the
switch, and the edit uses only a clip's picture anyway. No endpoint takes a seed, so a request's
`seed` is not sent and doesn't change the request hash.

The keyframe is uploaded inside `submit()`, after the reservation, and the request hash covers
its SHA-256 rather than the throwaway upload URL. A resumed job never uploads again. The clip
is downloaded, stored and probed inside the job's last poll, before the pipeline caches the
response.
"""

from dataclasses import dataclass
from pathlib import Path

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import UnusableInputError
from brstudio.hashing import sha256_hex
from brstudio.providers.base import GeneratedMedia, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallSpec
from brstudio.providers.higgsfield.bodies import (
    VideoFormat,
    video_body,
    video_format,
    video_params,
)
from brstudio.providers.higgsfield.client import (
    HiggsfieldClient,
    cached_media_path,
    parse_cached,
    unusable_output,
)
from brstudio.providers.higgsfield.common import (
    PROVIDER,
    HiggsfieldConfig,
    authorization,
    require_clip_length,
    require_prompt,
)
from brstudio.providers.higgsfield.costs import video_usd
from brstudio.providers.higgsfield.wire import (
    KEYFRAME_ROLE,
    CachedVideo,
    image_content_type,
    whole_seconds,
)
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe, MediaProbe
from brstudio.providers.retry import RetryingSender


@dataclass(frozen=True, slots=True)
class Keyframe:
    """The first frame of a clip, read once: its bytes, SHA-256 and MIME type."""

    data: bytes
    sha256: str
    content_type: str


def load_keyframe(path: Path) -> Keyframe:
    """The keyframe at `path`, or UnusableInputError if it can't be read or isn't an image."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise UnusableInputError(f"can't read the keyframe {path}: {error}") from error
    return Keyframe(data, sha256_hex(data), image_content_type(data))


@dataclass(frozen=True, slots=True)
class _VideoJob:
    """One clip: upload the keyframe and submit, then poll and store the clip once it's done."""

    client: HiggsfieldClient
    auth: Secret
    endpoint: str
    fmt: VideoFormat
    prompt: str
    seconds: int
    keyframe: Keyframe

    async def submit(self) -> str:
        image_url = await self.client.upload(
            self.auth, self.keyframe.data, self.keyframe.content_type
        )
        body = video_body(
            self.fmt, prompt=self.prompt, image_url=image_url, duration_s=self.seconds
        )
        return await self.client.submit(self.auth, self.endpoint, body)

    async def poll(self, job_id: str) -> CallOutcome | None:
        done = await self.client.finished(self.auth, job_id)
        if done is None:
            return None
        if done.video is None:
            raise unusable_output(job_id, "it completed without a video")
        stored = await self.client.store(job_id, done.video.url)
        info = stored.info
        if info.width is None or info.height is None:  # parse_probe guarantees both
            raise unusable_output(job_id, "the clip has no picture size")
        if info.duration_s is None:
            raise unusable_output(job_id, "the clip has no length")
        cached = CachedVideo(
            sha256=stored.sha256,
            width=info.width,
            height=info.height,
            duration_s=round(info.duration_s, 6),
        )
        return CallOutcome(cached.model_dump(mode="json"))


class HiggsfieldVideo:
    """A VideoGenerator backed by Higgsfield. Models are registry keys priced per `video_second`."""

    def __init__(  # noqa: PLR0913  (every adapter's five, plus the blob cache and the probe)
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        cache: ResponseCache,
        config: HiggsfieldConfig,
        probe: MediaProbe | None = None,
    ) -> None:
        require_online(settings, "HiggsfieldVideo")
        self._secrets = secrets
        self._pipeline = pipeline
        self._cache = cache
        self._config = config
        self._client = HiggsfieldClient(
            sender=sender, config=config, cache=cache, probe=probe or FFprobe()
        )

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        """A clip of at least `request.duration_s` from its keyframe, cached or from Higgsfield."""
        planned = _plan(self._config, request)
        auth = authorization(self._secrets.require(SecretName.HIGGSFIELD))
        job = _VideoJob(
            self._client,
            auth,
            planned.call.model,
            planned.fmt,
            request.prompt,
            planned.seconds,
            planned.keyframe,
        )
        call = planned.call
        result = await self._pipeline.run_job(call, job, poll_policy=self._config.video_poll)
        cached = parse_cached(CachedVideo, result.response, result.receipt)
        path = cached_media_path(self._cache, cached.sha256, result.receipt)
        return GeneratedMedia(
            path,
            cached.sha256,
            result.receipt,
            self._config.terms,
            duration_s=cached.duration_s,
            width=cached.width,
            height=cached.height,
        )


@dataclass(frozen=True, slots=True)
class _Planned:
    """A clip as it will be asked for: its body format, whole seconds, keyframe and the call."""

    fmt: VideoFormat
    seconds: int
    keyframe: Keyframe
    call: CallSpec


def estimate_cost(config: HiggsfieldConfig, request: VideoRequest) -> CallSpec:
    """The call HiggsfieldVideo would make for `request`, with its estimate. It reads the
    keyframe (its hash is an input) but needs no key and no network (a dry run prices with
    it)."""
    return _plan(config, request).call


def _plan(config: HiggsfieldConfig, request: VideoRequest) -> _Planned:
    """The clip's length, keyframe and call, once the inputs are known to fit the model."""
    spec = config.model(request.model_key, PriceUnit.VIDEO_SECOND)
    fmt = video_format(request.model_key, spec)
    require_prompt(request.model_key, spec, request.prompt)
    seconds = whole_seconds(request.duration_s)
    require_clip_length(request.model_key, spec, seconds)
    if request.keyframe is None:
        raise UnusableInputError("a Higgsfield clip animates a keyframe; the request has none")
    keyframe = load_keyframe(request.keyframe)
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=video_params(fmt, endpoint=spec.model_id, prompt=request.prompt, duration_s=seconds),
        estimate_usd=video_usd(spec, seconds),
        production_id=request.production_id,
        inputs={KEYFRAME_ROLE: keyframe.sha256},
    )
    return _Planned(fmt, seconds, keyframe, call)
