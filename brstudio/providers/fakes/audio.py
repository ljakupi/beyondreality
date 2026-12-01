"""Fake speech, alignment, music and sound effects: real 48 kHz WAV tones, $0, no licence."""

from brstudio.providers.base import (
    AlignRequest,
    AlignResult,
    GeneratedMedia,
    SoundRequest,
    SpeechRequest,
    WordTiming,
)
from brstudio.providers.fakes.common import free_receipt
from brstudio.providers.fakes.media import MediaMaker

WORDS_PER_SECOND = 2.5  # 150 words a minute, a calm narration pace
MIN_SPEECH_S = 1.0
_SPOKEN_SHARE = 0.9  # each word fills 90% of its slot, so words never touch


class FakeSpeech:
    """Speech as a tone lasting as long as the text would take to read aloud at its speed."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[SpeechRequest] = []

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        """A 220 Hz tone of the narration's reading time, at the `speed` setting (default 1)."""
        self.requests.append(request)
        rate = WORDS_PER_SECOND * request.settings.get("speed", 1.0)
        duration = round(max(MIN_SPEECH_S, len(request.text.split()) / rate), 3)
        media = await self._maker.tone(duration, frequency_hz=220)
        return GeneratedMedia(
            media.path, media.sha256, free_receipt(request), None, duration_s=duration
        )


class FakeAligner:
    """Spreads the text's words evenly over the audio's real duration."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[AlignRequest] = []

    async def align(self, request: AlignRequest) -> AlignResult:
        """Every word, in order, inside the audio, without overlaps."""
        self.requests.append(request)
        duration = await self._maker.duration_s(request.audio)
        words = request.text.split()
        slot = duration / max(len(words), 1)
        timings = tuple(
            WordTiming(word, round(i * slot, 3), round(i * slot + slot * _SPOKEN_SHARE, 3))
            for i, word in enumerate(words)
        )
        return AlignResult(timings, free_receipt(request))


class FakeMusic:
    """Music as a 330 Hz tone of the requested length."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[SoundRequest] = []

    async def compose(self, request: SoundRequest) -> GeneratedMedia:
        """A tone lasting `request.duration_s`."""
        self.requests.append(request)
        media = await self._maker.tone(request.duration_s, frequency_hz=330)
        return GeneratedMedia(
            media.path, media.sha256, free_receipt(request), None, duration_s=request.duration_s
        )


class FakeSfx:
    """A sound effect as a 550 Hz tone of the requested length."""

    def __init__(self, maker: MediaMaker) -> None:
        self._maker = maker
        self.requests: list[SoundRequest] = []

    async def generate(self, request: SoundRequest) -> GeneratedMedia:
        """A tone lasting `request.duration_s`."""
        self.requests.append(request)
        media = await self._maker.tone(request.duration_s, frequency_hz=550)
        return GeneratedMedia(
            media.path, media.sha256, free_receipt(request), None, duration_s=request.duration_s
        )
