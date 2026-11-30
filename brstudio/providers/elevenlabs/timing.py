"""Turning ElevenLabs' word timings into ones the Alignment contract accepts.

The contract (brstudio/contracts/alignment.py) wants non-blank words, in order, without
overlaps, inside the audio. ElevenLabs' timings are close to that but not promised to be: a
word may start a few milliseconds before the previous one ends, or end just past the audio.
Slips of up to SLIP_TOLERANCE_S are trimmed; anything larger means the alignment is wrong,
and raises. Assigning each word to its script line (`line_id`) is the narration stage's job.
"""

import math
from collections.abc import Sequence
from typing import Final

from brstudio.providers.elevenlabs.wire import CachedWord, VendorWord

# How far a timing may slip past a neighbour or the audio's end and still be trimmed.
SLIP_TOLERANCE_S: Final = 0.05
_DECIMALS: Final = 3  # millisecond precision, as the fakes give


def clean_words(words: Sequence[VendorWord], duration_s: float) -> tuple[CachedWord, ...]:
    """The spoken words in order, trimmed into the audio. Raises ValueError if they can't be."""
    cleaned: list[CachedWord] = []
    for index, word in enumerate(words):
        text = word.text.strip()
        if not text:  # the gaps between words
            continue
        name = f"word {index} ({text!r})"
        start, end = round(word.start, _DECIMALS), round(word.end, _DECIMALS)
        if end < start:
            raise ValueError(f"{name} ends at {end} s, before it starts at {start} s")
        if cleaned:
            start = _not_before(start, cleaned[-1].end_s, name, "the previous word ends")
        else:
            start = _not_before(start, 0.0, name, "the audio starts")
        end = _not_after(max(end, start), duration_s, name)
        cleaned.append(CachedWord(text=text, start_s=min(start, end), end_s=end))
    if not cleaned:
        raise ValueError("the alignment has no words")
    return tuple(cleaned)


def _not_before(start: float, floor: float, name: str, what: str) -> float:
    if start >= floor:
        return start
    if floor - start > SLIP_TOLERANCE_S:
        raise ValueError(f"{name} starts at {start} s, before {what} at {floor} s")
    return floor


def _not_after(end: float, duration_s: float, name: str) -> float:
    """`end`, or the audio's last whole millisecond if `end` slipped just past it.

    The ceiling is floored, never rounded: rounding could put a word up to half a millisecond
    after the audio, which the Alignment contract refuses.
    """
    ceiling = _floor_ms(duration_s)
    if end <= ceiling:
        return end
    if end - duration_s > SLIP_TOLERANCE_S:
        raise ValueError(f"{name} ends at {end} s, after the audio ends at {duration_s:.3f} s")
    return ceiling


def _floor_ms(seconds: float) -> float:
    """`seconds` rounded down to a whole millisecond (1.001 stays 1.001, not 1.000)."""
    return math.floor(round(seconds * 1000, 6)) / 1000
