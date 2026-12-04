"""HiggsfieldVideo: a clip that animates a keyframe, as an async Higgsfield request.

Docs read 2026-12-01 are listed in `wire.py`, `bodies.py`, `costs.py` and `common.py` (terms).
The registry entry's `request_format` picks the body (`bodies.py`). The model makes whole
seconds, so the length asked for is rounded up, checked against the model's
`min_clip_s`/`max_clip_s` and priced per second, all before the pipeline reserves budget; the
edit trims the clip to the cut. Clips are asked for without sound where the endpoint has the
switch, and the edit uses only a clip's picture anyway. No endpoint takes a seed, so a request's
`seed` is not sent and doesn't change the request hash.

The keyframe, and an end frame if the request has one (#138), are uploaded inside `submit()`,
after the reservation (`inputs.py`), and the request hash covers their SHA-256s rather than the
throwaway upload URLs. A resumed job never uploads again. A format without an end frame refuses
one before anything is reserved. The clip is downloaded, stored and probed inside the job's last
poll, before the pipeline caches the response.
"""

from dataclasses import dataclass

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import UnusableInputError
from brstudio.providers.base import GeneratedMedia, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallSpec
from brstudio.providers.higgsfield.bodies import (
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
from brstudio.providers.higgsfield.inputs import (
    InputFile,
    input_hashes,
    load_input,
    upload_inputs,
    with_urls,
)
from brstudio.providers.higgsfield.wire import (
    END_FRAME_ROLE,
    KEYFRAME_ROLE,
    Body,
    CachedVideo,
    whole_seconds,
)
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe, MediaProbe
from brstudio.providers.retry import RetryingSender


@dataclass(frozen=True, slots=True)
class _VideoJob:
    """One clip: upload its frames and submit, then poll and store the clip once it's done."""

    client: HiggsfieldClient
    auth: Secret
    endpoint: str
    body: Body
    frames: tuple[InputFile, ...]

    async def submit(self) -> str:
        urls = await upload_inputs(self.client, self.auth, self.frames)
        return await self.client.submit(self.auth, self.endpoint, with_urls(self.body, urls))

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
        call = planned.call
        auth = authorization(self._secrets.require(SecretName.HIGGSFIELD))
        job = _VideoJob(self._client, auth, call.model, planned.body, planned.frames)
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
    """A clip as it will be asked for: its body (frames named by role), frames and the call."""

    body: Body
    frames: tuple[InputFile, ...]
    call: CallSpec


def estimate_cost(config: HiggsfieldConfig, request: VideoRequest) -> CallSpec:
    """The call HiggsfieldVideo would make for `request`, with its estimate. It reads the
    keyframe and end frame (their hashes are inputs) but needs no key and no network (a dry run
    prices with it)."""
    return _plan(config, request).call


def _plan(config: HiggsfieldConfig, request: VideoRequest) -> _Planned:
    """The clip's body, frames and call, once the inputs are known to fit the model."""
    spec = config.model(request.model_key, PriceUnit.VIDEO_SECOND)
    fmt = video_format(request.model_key, spec)
    require_prompt(request.model_key, spec, request.prompt)
    seconds = whole_seconds(request.duration_s)
    require_clip_length(request.model_key, spec, seconds)
    if request.keyframe is None:
        raise UnusableInputError("a Higgsfield clip animates a keyframe; the request has none")
    params = video_params(
        fmt,
        endpoint=spec.model_id,
        prompt=request.prompt,
        duration_s=seconds,
        end_frame=request.end_frame is not None,
    )
    frames = [load_input(request.keyframe, KEYFRAME_ROLE)]
    if request.end_frame is not None:
        frames.append(load_input(request.end_frame, END_FRAME_ROLE))
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=params,
        estimate_usd=video_usd(spec, seconds),
        production_id=request.production_id,
        inputs=input_hashes(frames),
    )
    body = params["body"]
    if not isinstance(body, dict):  # video_params always builds a dict; kept for the types
        raise TypeError("video_params built no body")
    return _Planned(body, tuple(frames), call)
