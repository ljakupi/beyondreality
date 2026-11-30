"""The HTTP a Higgsfield job needs: submit, poll, upload an input, download and store an output.

Every request goes through the RetryingSender, so 429, 5xx and dropped connections are retried
and anything else fails at once. Only Higgsfield's own API gets the `Authorization` header: the
presigned upload and the output downloads go to storage hosts, which must never see the key.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import httpx
from pydantic import BaseModel, ValidationError

from brstudio.config.secrets import Secret
from brstudio.contracts.base import validation_problems
from brstudio.errors import CacheError, MediaProbeError, ProviderJobFailedError
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallReceipt
from brstudio.providers.higgsfield.common import (
    PROVIDER,
    HiggsfieldConfig,
    unexpected,
    unreadable_cache_entry,
)
from brstudio.providers.higgsfield.wire import (
    AUTH_HEADER,
    COMPLETED,
    IDEMPOTENCY_HEADER,
    NOT_CHARGED,
    RUNNING,
    UPLOAD_PATH,
    Accepted,
    Body,
    RequestStatus,
    UploadSlot,
    is_request_id,
)
from brstudio.providers.probe import MediaInfo, MediaProbe
from brstudio.providers.retry import RetryingSender

_ERROR_CHARS = 200
_FREE = Decimal(0)


def new_idempotency_key() -> str:
    """A fresh key for one submission (Higgsfield recommends UUIDs)."""
    return str(uuid.uuid4())


@dataclass(frozen=True, slots=True)
class StoredOutput:
    """A downloaded output, in the blob cache, with what FFprobe read from it."""

    sha256: str
    path: Path
    info: MediaInfo


class HiggsfieldClient:
    """Talks to Higgsfield for one adapter. `new_key` makes each submission's idempotency key."""

    def __init__(
        self,
        *,
        sender: RetryingSender,
        config: HiggsfieldConfig,
        cache: ResponseCache,
        probe: MediaProbe,
        new_key: Callable[[], str] = new_idempotency_key,
    ) -> None:
        self._sender = sender
        self._config = config
        self._cache = cache
        self._probe = probe
        self._new_key = new_key

    async def submit(self, auth: Secret, endpoint: str, body: Body) -> str:
        """Start a generation and return its request id.

        The idempotency key is made once here, so the sender's retries of this submission
        reuse it and Higgsfield never runs it twice.
        """
        headers = {AUTH_HEADER: auth.reveal(), IDEMPOTENCY_HEADER: self._new_key()}
        response = await self._send("POST", self._config.url(endpoint), json=body, headers=headers)
        accepted = _parse(Accepted, response)
        if not is_request_id(accepted.request_id):
            raise unexpected(f"request id {accepted.request_id[:80]!r} isn't usable")
        return accepted.request_id

    async def finished(self, auth: Secret, job_id: str) -> RequestStatus | None:
        """The completed request, or None while it runs.

        A request that ended without output raises ProviderJobFailedError at $0, because
        Higgsfield charges only completed requests. A status this adapter doesn't know raises
        ProviderResponseError and leaves the job open, so a rerun asks again.
        """
        url = self._config.url(f"/requests/{job_id}/status")
        response = await self._send("GET", url, headers={AUTH_HEADER: auth.reveal()})
        status = _parse(RequestStatus, response)
        if status.status in RUNNING:
            return None
        if status.status == COMPLETED:
            return status
        if status.status in NOT_CHARGED:
            detail = "" if status.error is None else f": {str(status.error)[:_ERROR_CHARS]}"
            raise ProviderJobFailedError(
                f"higgsfield request {job_id} ended {status.status}{detail}",
                provider=PROVIDER.value,
                job_id=job_id,
                cost_usd=_FREE,
            )
        raise unexpected(f"request {job_id} has status {status.status[:40]!r}")

    async def upload(self, auth: Secret, data: bytes, content_type: str) -> str:
        """Upload an input file and return the URL a generation request can read it from."""
        response = await self._send(
            "POST",
            self._config.url(UPLOAD_PATH),
            json={"content_type": content_type},
            headers={AUTH_HEADER: auth.reveal()},
        )
        slot = _parse(UploadSlot, response)
        _require_https(slot.upload_url, "upload URL")
        _require_https(slot.public_url, "public URL")
        await self._send("PUT", slot.upload_url, content=data, headers=slot.upload_headers)
        return slot.public_url

    async def store(self, url: str) -> StoredOutput:
        """Download an output into the blob cache and read its size and length."""
        _require_https(url, "output URL")
        response = await self._send("GET", url)
        if not response.content:
            raise unexpected("the output file is empty")
        digest = self._cache.put_blob(response.content)
        path = self._cache.blob_path(digest)
        if path is None:  # put_blob just wrote it
            raise unexpected(f"blob {digest} vanished from the cache")
        try:
            info = await self._probe.probe(path)
        except MediaProbeError as error:
            raise unexpected(f"the output isn't readable media: {error}") from error
        return StoredOutput(digest, path, info)

    async def _send(
        self,
        method: str,
        url: str,
        *,
        json: object = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        request = httpx.Request(
            method,
            url,
            json=json,
            content=content,
            headers=headers,
            extensions={"timeout": self._config.timeout()},
        )
        return await self._sender.send(request)


def cached_media_path(cache: ResponseCache, sha256: str, receipt: CallReceipt) -> Path:
    """The verified blob a cached response names, or ProviderResponseError saying how to redo it."""
    try:
        path = cache.blob_path(sha256, verify=True)
    except CacheError as error:
        raise unreadable_cache_entry(receipt, str(error)) from error
    if path is None:
        raise unreadable_cache_entry(receipt, "its media is missing from the cache")
    return path


def parse_cached[T: BaseModel](model: type[T], response: object, receipt: CallReceipt) -> T:
    """A cached response in `model`'s shape, or ProviderResponseError saying how to redo it."""
    try:
        return model.model_validate(response)
    except ValidationError as error:  # an entry written by an older adapter
        problems = "; ".join(validation_problems(error))
        raise unreadable_cache_entry(receipt, problems[:300]) from error


def _parse[T: BaseModel](model: type[T], response: httpx.Response) -> T:
    try:
        return model.model_validate_json(response.content)
    except ValidationError as error:
        raise unexpected("; ".join(validation_problems(error))[:300]) from error


def _require_https(url: str, what: str) -> None:
    try:
        scheme = httpx.URL(url).scheme
    except httpx.InvalidURL as error:
        raise unexpected(f"the {what} isn't a URL") from error
    if scheme != "https":
        raise unexpected(f"the {what} isn't HTTPS")
