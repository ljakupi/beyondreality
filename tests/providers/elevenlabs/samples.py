"""What the ElevenLabs cassettes were written with, and tiny WAV files for the tests.

The cassettes in tests/cassettes/elevenlabs/ were built from the documented request and
response shapes (until #21 records real ones): each request is exactly what the adapter sends
for these inputs, and each response follows ElevenLabs' API reference.
"""

import io
import wave

VOICE_ID = "Br4ndNarr4torV01ce00"  # 20 characters, like a real ElevenLabs voice id
SPEECH_TEXT = "Saturn's rings are mostly water ice."
SPEECH_SETTINGS = {
    "stability": 0.5,
    "similarity_boost": 0.75,
    "style": 0.0,
    "use_speaker_boost": True,
    "speed": 1.0,
}
SPEECH_SECONDS = 0.1  # the cassette's audio: 0.1 s of 48 kHz silence
MUSIC_PROMPT = "Slow ambient synth pads, awe and wonder, no drums."
MUSIC_SECONDS = 0.1  # the cassette asks for 0.1 s (the test registry allows it) to stay small
SFX_PROMPT = "A deep spacecraft engine rumble."
SFX_SECONDS = 0.5  # the API's shortest effect
ALIGN_TEXT = "Saturn's rings are mostly water ice."
ALIGN_SECONDS = 2.0  # the cassette's audio: 2 s of 8 kHz 8-bit silence (aligning takes any WAV)
ALIGN_RATE_HZ = 8_000
# The words ElevenLabs answered with, as its API reference shapes them (gaps included).
ALIGN_WORDS = (
    ("Saturn's", 0.08, 0.52),
    (" ", 0.52, 0.56),
    ("rings", 0.56, 0.9),
    (" ", 0.9, 0.94),
    ("are", 0.94, 1.08),
    (" ", 1.08, 1.12),
    ("mostly", 1.12, 1.45),
    (" ", 1.45, 1.48),
    ("water", 1.48, 1.74),
    (" ", 1.74, 1.78),
    ("ice.", 1.78, 2.0),
)


def align_wav() -> bytes:
    """The audio the alignment cassette was written with."""
    return silent_wav(ALIGN_SECONDS, rate_hz=ALIGN_RATE_HZ, sample_bytes=1)


def silent_wav(seconds: float, *, rate_hz: int = 48_000, sample_bytes: int = 2) -> bytes:
    """A mono WAV file of `seconds` of silence."""
    frames = round(seconds * rate_hz)
    silence = b"\x80" if sample_bytes == 1 else b"\x00" * sample_bytes  # 8-bit WAV is unsigned
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(sample_bytes)
        writer.setframerate(rate_hz)
        writer.writeframes(silence * frames)
    return buffer.getvalue()


def with_data_size(wav: bytes, size: int) -> bytes:
    """`wav` with its data chunk's size field set to `size`, as a streamed WAV may have it."""
    at = wav.index(b"data") + 4
    return wav[:at] + size.to_bytes(4, "little") + wav[at + 4 :]


def silent_pcm(seconds: float, *, channels: int, rate_hz: int = 48_000) -> bytes:
    """Raw 16-bit little-endian PCM silence, as the Music API sends it."""
    return b"\x00" * (round(seconds * rate_hz) * channels * 2)
