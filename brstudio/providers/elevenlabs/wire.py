"""What goes over the wire to ElevenLabs, and the shapes the cache keeps.

Read 2026-11-30:
- https://elevenlabs.io/docs/api-reference/text-to-speech/convert.md
- https://elevenlabs.io/docs/api-reference/forced-alignment/create.md
- https://elevenlabs.io/docs/capabilities/forced-alignment.md

- https://elevenlabs.io/docs/api-reference/music/compose.md
- https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert.md

Speech, music and sound effects are each one POST with a JSON body, answered with the audio
file itself (`AudioCall`). The hashed params hold the endpoint path, the query and the body, so
a change to any of them (the voice, the format, a setting) is a new request.

- Text to speech: `POST /v1/text-to-speech/{voice_id}?output_format=wav_48000`, with `text`,
  `model_id` and `voice_settings`.
- Music: `POST /v1/music?output_format=pcm_48000`, with `prompt`, `music_length_ms`, `model_id`
  and `force_instrumental` (always true: music beds carry no lyrics). The API has no WAV output.
- Sound effects: `POST /v1/sound-generation?output_format=wav_48000`, with `text`,
  `duration_seconds`, `model_id`, `prompt_influence` (pinned at the API's default, 0.3, so a
  changed default can't change the sound) and `loop` (false).

Forced alignment: `POST /v1/forced-alignment`, multipart with the audio `file` and its `text`,
answered with `words` (`text`, `start`, `end` in seconds, `loss`), `characters` and an overall
`loss`. The hashed params name the audio by its input role (`input:audio`), and the hash covers
its SHA-256 through the call's `inputs`. The multipart boundary is derived from that SHA-256, so
the same request always has the same bytes (and replays against a cassette).

Only 422 errors are documented (`{"detail": [...]}`); every non-2xx answer becomes a typed
error in the RetryingSender, which retries only 429, 5xx and timeouts.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from brstudio.errors import UnusableInputError

type Body = dict[str, object]

API_BASE: Final = "https://api.elevenlabs.io/v1"
KEY_HEADER: Final = "xi-api-key"
OUTPUT_FORMAT: Final = "wav_48000"
MUSIC_OUTPUT_FORMAT: Final = "pcm_48000"
SAMPLE_RATE_HZ: Final = 48_000
PROMPT_INFLUENCE: Final = 0.3
AUDIO_ROLE: Final = "audio"
AUDIO_FILENAME: Final = "narration.wav"
INPUT_PREFIX: Final = "input:"
PLACEHOLDER_PREFIX: Final = "placeholder-"
# What `voice_settings` takes (the brand bible's VoiceSettings). Anything else is a typo.
VOICE_SETTINGS: Final = frozenset(
    {"stability", "similarity_boost", "style", "use_speaker_boost", "speed"}
)
_VOICE_ID: Final = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True, slots=True)
class AudioCall:
    """One request answered with an audio file: the endpoint, its query and the JSON body."""

    path: str
    query: Mapping[str, str]
    body: Body

    def params(self) -> Body:
        """What the request hash covers: everything that changes the audio."""
        return {"path": self.path, "query": dict(sorted(self.query.items())), "body": self.body}


def speech_call(
    *,
    text: str,
    voice_id: str,
    settings: Mapping[str, float],
    model_id: str,
    seed: int | None = None,
) -> AudioCall:
    """The request for `text` in `voice_id`. Raises UnusableInputError for a bad voice.

    A `seed` asks for another take of the same text (the API samples deterministically for a
    given seed, best effort); None leaves it out, so the request is the voice's first take.
    """
    if voice_id.startswith(PLACEHOLDER_PREFIX):
        raise UnusableInputError(
            f"voice {voice_id!r} is a placeholder: choose an ElevenLabs voice in "
            "brand/brand_bible.yaml first"
        )
    if not _VOICE_ID.fullmatch(voice_id):
        raise UnusableInputError(f"{voice_id!r} isn't an ElevenLabs voice id")
    unknown = sorted(set(settings) - VOICE_SETTINGS)
    if unknown:
        raise UnusableInputError(f"unknown voice settings: {', '.join(unknown)}")
    body: Body = {"text": text, "model_id": model_id}
    if settings:
        body["voice_settings"] = dict(sorted(settings.items()))
    if seed is not None:
        body["seed"] = seed
    return AudioCall(f"/text-to-speech/{voice_id}", {"output_format": OUTPUT_FORMAT}, body)


def music_call(*, prompt: str, length_ms: int, model_id: str) -> AudioCall:
    """The request for an instrumental music bed `length_ms` long."""
    body: Body = {
        "prompt": prompt,
        "music_length_ms": length_ms,
        "model_id": model_id,
        "force_instrumental": True,
    }
    return AudioCall("/music", {"output_format": MUSIC_OUTPUT_FORMAT}, body)


def sfx_call(*, prompt: str, duration_s: float, model_id: str) -> AudioCall:
    """The request for a sound effect `duration_s` long."""
    body: Body = {
        "text": prompt,
        "duration_seconds": duration_s,
        "model_id": model_id,
        "prompt_influence": PROMPT_INFLUENCE,
        "loop": False,
    }
    return AudioCall("/sound-generation", {"output_format": OUTPUT_FORMAT}, body)


def alignment_params(text: str) -> Body:
    """What the request hash covers for an alignment, besides the audio's SHA-256."""
    return {"text": text, "file": f"{INPUT_PREFIX}{AUDIO_ROLE}"}


def multipart_boundary(audio_sha256: str) -> str:
    """A boundary that is the same for the same audio, and won't occur inside it."""
    return f"brstudio-{audio_sha256[:40]}"


class _Vendor(BaseModel):
    """A part of ElevenLabs' response: unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class VendorWord(_Vendor):
    """One word of a forced alignment, as ElevenLabs sends it."""

    text: str
    start: float = Field(allow_inf_nan=False)
    end: float = Field(allow_inf_nan=False)
    loss: float | None = None


class ForcedAlignment(_Vendor):
    """The forced-alignment response. `characters` isn't used, so it isn't parsed."""

    words: tuple[VendorWord, ...]
    loss: float | None = None


class _Cached(BaseModel):
    """What the cache keeps: closed, so an entry from another shape fails to parse."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CachedAudio(_Cached):
    """Generated audio, as cached: the WAV's blob hash, length and sample rate."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration_s: float = Field(gt=0, allow_inf_nan=False)
    sample_rate_hz: int = Field(gt=0)


class CachedWord(_Cached):
    """A timed word, as cached."""

    text: str = Field(min_length=1)
    start_s: float = Field(ge=0, allow_inf_nan=False)
    end_s: float = Field(ge=0, allow_inf_nan=False)


class CachedAlignment(_Cached):
    """An alignment, as cached: the cleaned-up words and ElevenLabs' overall loss."""

    words: tuple[CachedWord, ...] = Field(min_length=1)
    loss: float | None
