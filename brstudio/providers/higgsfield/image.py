"""HiggsfieldImage: keyframe stills from a prompt, as an async Higgsfield request.

Docs read 2026-12-01 are listed in `wire.py`, `bodies.py`, `costs.py` and `common.py` (terms).
The registry entry's `request_format` picks the body (`bodies.py`). The size asked for becomes
the model's aspect ratio and resolution, so it must be a shape the model makes; the still that
comes back may differ in pixels (a 2k still is larger than 1920x1080), and the result reports
what FFprobe read. The prompt, size, seed and key are checked before the pipeline reserves
budget. The still is downloaded, stored and probed *inside* the job's last poll, before the
pipeline caches the response, so a cached response always names stored media.
"""

from dataclasses import dataclass

from brstudio.config.models import PriceUnit
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import GeneratedMedia, ImageRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallSpec
from brstudio.providers.higgsfield.bodies import image_format, image_request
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
    require_prompt,
)
from brstudio.providers.higgsfield.costs import image_usd
from brstudio.providers.higgsfield.wire import Body, CachedImage
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe, MediaProbe
from brstudio.providers.retry import RetryingSender


@dataclass(frozen=True, slots=True)
class _ImageJob:
    """One still: submit the request, then poll it and store the image once it's done."""

    client: HiggsfieldClient
    auth: Secret
    endpoint: str
    body: Body

    async def submit(self) -> str:
        return await self.client.submit(self.auth, self.endpoint, self.body)

    async def poll(self, job_id: str) -> CallOutcome | None:
        done = await self.client.finished(self.auth, job_id)
        if done is None:
            return None
        if not done.images:
            raise unusable_output(job_id, "it completed without an image")
        stored = await self.client.store(job_id, done.images[0].url)
        width, height = stored.info.width, stored.info.height
        if width is None or height is None:  # parse_probe guarantees both; kept for the types
            raise unusable_output(job_id, "the image has no size")
        cached = CachedImage(sha256=stored.sha256, width=width, height=height)
        return CallOutcome(cached.model_dump(mode="json"))


class HiggsfieldImage:
    """An ImageGenerator backed by Higgsfield. Models are registry keys priced per `image`."""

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
        require_online(settings, "HiggsfieldImage")
        self._secrets = secrets
        self._pipeline = pipeline
        self._cache = cache
        self._config = config
        self._client = HiggsfieldClient(
            sender=sender, config=config, cache=cache, probe=probe or FFprobe()
        )

    async def generate(self, request: ImageRequest) -> GeneratedMedia:
        """A still in the shape asked for, from the cache or from Higgsfield."""
        body, call = _plan(self._config, request)
        auth = authorization(self._secrets.require(SecretName.HIGGSFIELD))
        job = _ImageJob(self._client, auth, call.model, body)
        result = await self._pipeline.run_job(call, job, poll_policy=self._config.image_poll)
        cached = parse_cached(CachedImage, result.response, result.receipt)
        path = cached_media_path(self._cache, cached.sha256, result.receipt)
        return GeneratedMedia(
            path,
            cached.sha256,
            result.receipt,
            self._config.terms,
            width=cached.width,
            height=cached.height,
        )


def estimate_cost(config: HiggsfieldConfig, request: ImageRequest) -> CallSpec:
    """The call HiggsfieldImage would make for `request`, with its estimate. Pure: no key, no
    network (a dry run prices with it)."""
    return _plan(config, request)[1]


def _plan(config: HiggsfieldConfig, request: ImageRequest) -> tuple[Body, CallSpec]:
    """The body to submit and the pipeline's call for it, once the prompt is known to fit."""
    spec = config.model(request.model_key, PriceUnit.IMAGE)
    fmt = image_format(request.model_key, spec)
    require_prompt(request.model_key, spec, request.prompt)
    body, params = image_request(
        fmt,
        endpoint=spec.model_id,
        prompt=request.prompt,
        width=request.width,
        height=request.height,
        seed=request.seed,
    )
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=params,
        estimate_usd=image_usd(spec),
        production_id=request.production_id,
    )
    return body, call
