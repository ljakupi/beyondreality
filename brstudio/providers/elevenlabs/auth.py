"""The ElevenLabs doctor probe: the key works, and it holds every permission the adapters use.

ElevenLabs keys are scoped per endpoint, and a key can't list its own permissions. So:

- `GET /user` proves the key is valid and shows plan usage. A key without the User permission
  answers `missing_permissions` instead of `invalid_api_key`, which still proves it's valid.
- Each permission is probed with a request built to fail validation, so nothing is generated:
  an unknown voice for Text to Speech, a file that isn't audio for Forced Alignment, a length
  below the minimum for Music and Sound Effects. `missing_permissions` (seen live) or
  `insufficient_permissions` (the error docs) means the key lacks it; any other refusal means
  the request got past the permission check.

That text-to-speech probe is known to work this way. For the others it's inferred: if
ElevenLabs validated a body before checking the permission, a key without it would pass here
and fail on its first real call (docs/ARCHITECTURE.md, "Doctor auth checks").
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from brstudio.config.secrets import Secret, SecretName
from brstudio.doctor.base import Status
from brstudio.errors import ProviderRequestError
from brstudio.providers.auth import Finding, auth_request, run_all
from brstudio.providers.elevenlabs.wire import API_BASE, KEY_HEADER
from brstudio.providers.retry import RetryingSender

_PERMISSION_ERRORS: Final = ("missing_permissions", "insufficient_permissions")
# A well-formed voice id that no voice has, so text-to-speech refuses before generating.
PROBE_VOICE_ID: Final = "brstudioDoctorProbe0"
PROBE_TEXT: Final = "doctor"
_NOT_AUDIO: Final = b"not audio"

type Build = Callable[[str, Mapping[str, str]], httpx.Request]


@dataclass(frozen=True, slots=True)
class Permission:
    """One permission the adapters need, and a request that can't generate anything."""

    label: str
    build: Build


def _tts(base: str, headers: Mapping[str, str]) -> httpx.Request:
    body = {"text": PROBE_TEXT}  # the default model: which one doesn't matter here
    return auth_request(
        "POST", f"{base}/text-to-speech/{PROBE_VOICE_ID}", headers=headers, json=body
    )


def _align(base: str, headers: Mapping[str, str]) -> httpx.Request:
    files = {"file": ("probe.wav", _NOT_AUDIO, "audio/wav")}
    data = {"text": PROBE_TEXT}
    return auth_request("POST", f"{base}/forced-alignment", headers=headers, data=data, files=files)


def _music(base: str, headers: Mapping[str, str]) -> httpx.Request:
    body = {"prompt": PROBE_TEXT, "music_length_ms": 1, "force_instrumental": True}
    return auth_request("POST", f"{base}/music", headers=headers, json=body)


def _sfx(base: str, headers: Mapping[str, str]) -> httpx.Request:
    body = {"text": PROBE_TEXT, "duration_seconds": 0.01}
    return auth_request("POST", f"{base}/sound-generation", headers=headers, json=body)


PERMISSIONS: Final = (
    Permission("Text to Speech", _tts),
    Permission("Forced Alignment", _align),
    Permission("Music", _music),
    Permission("Sound Effects", _sfx),
)


class _Subscription(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tier: str
    character_count: int
    character_limit: int


class _User(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subscription: _Subscription


def lacks_permission(error: ProviderRequestError) -> bool:
    """Whether ElevenLabs refused the request because the key lacks a permission."""
    return error.status_code in (401, 403) and any(
        code in error.body for code in _PERMISSION_ERRORS
    )


@dataclass(frozen=True, slots=True)
class ElevenLabsAuthProbe:
    """The key is valid and may use Text to Speech, Forced Alignment, Music and Sound Effects."""

    base_url: str = API_BASE

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding:
        headers = {KEY_HEADER: key.reveal()}
        usage = await self._usage(sender, headers)  # raises if the key itself is refused
        allowed = await run_all([self._allowed(sender, p, headers) for p in PERMISSIONS])
        missing = [p.label for p, ok in zip(PERMISSIONS, allowed, strict=True) if not ok]
        if missing:
            return Finding(
                Status.FAIL,
                f"the key works, but lacks: {', '.join(missing)}",
                "Give the key those permissions (elevenlabs.io, Developers, API keys), "
                f"or store a new one: uv run br secrets set {SecretName.ELEVENLABS.value}",
            )
        return Finding(Status.OK, f"key works; {_labels()} allowed; {usage}")

    async def _usage(self, sender: RetryingSender, headers: Mapping[str, str]) -> str:
        """The plan and its usage, or why they can't be shown."""
        try:
            response = await sender.send(auth_request("GET", self._url("/user"), headers=headers))
        except ProviderRequestError as error:
            if lacks_permission(error):
                return "plan usage hidden (no User permission)"
            raise
        try:
            plan = _User.model_validate_json(response.content).subscription
        except ValidationError:
            return "plan usage unreadable"
        return (
            f"{plan.tier} plan, {plan.character_count:,} of {plan.character_limit:,} credits used"
        )

    async def _allowed(
        self, sender: RetryingSender, permission: Permission, headers: Mapping[str, str]
    ) -> bool:
        try:
            await sender.send(permission.build(self.base_url.rstrip("/"), headers))
        except ProviderRequestError as error:
            return not lacks_permission(error)
        return True

    def _url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}{path}"


def _labels() -> str:
    labels = [p.label for p in PERMISSIONS]
    return f"{', '.join(labels[:-1])} and {labels[-1]}"
