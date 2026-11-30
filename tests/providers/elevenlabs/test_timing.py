import pytest

from brstudio.providers.elevenlabs.timing import SLIP_TOLERANCE_S, clean_words
from brstudio.providers.elevenlabs.wire import CachedWord, VendorWord


def _words(*timings: tuple[str, float, float]) -> tuple[VendorWord, ...]:
    return tuple(VendorWord(text=t, start=s, end=e) for t, s, e in timings)


def _timings(words: tuple[CachedWord, ...]) -> list[tuple[str, float, float]]:
    return [(w.text, w.start_s, w.end_s) for w in words]


def test_elevenlabs_clean_words_drops_gaps_and_strips_text() -> None:
    words = _words(("Saturn's", 0.1, 0.5), (" ", 0.5, 0.6), (" rings ", 0.6, 0.9))

    assert _timings(clean_words(words, 1.0)) == [("Saturn's", 0.1, 0.5), ("rings", 0.6, 0.9)]


def test_elevenlabs_clean_words_rounds_to_milliseconds() -> None:
    words = _words(("ice", 0.12345, 0.67891))

    assert _timings(clean_words(words, 1.0)) == [("ice", 0.123, 0.679)]


def test_elevenlabs_clean_words_trims_a_small_overlap() -> None:
    words = _words(("water", 0.5, 1.0), ("ice", 0.98, 1.3))

    assert _timings(clean_words(words, 2.0))[1] == ("ice", 1.0, 1.3)


def test_elevenlabs_clean_words_refuses_a_large_overlap() -> None:
    words = _words(("water", 0.5, 1.0), ("ice", 1.0 - SLIP_TOLERANCE_S - 0.01, 1.3))

    with pytest.raises(ValueError, match=r"word 1 \('ice'\) starts .* before the previous word"):
        clean_words(words, 2.0)


def test_elevenlabs_clean_words_trims_a_slightly_negative_start() -> None:
    words = _words(("ice", -0.01, 0.4))

    assert _timings(clean_words(words, 1.0)) == [("ice", 0.0, 0.4)]


def test_elevenlabs_clean_words_trims_an_end_just_past_the_audio() -> None:
    words = _words(("ice", 0.5, 1.03))

    assert _timings(clean_words(words, 1.0)) == [("ice", 0.5, 1.0)]


def test_elevenlabs_clean_words_keeps_a_word_starting_just_past_the_audio_inside_it() -> None:
    words = _words(("ice", 1.02, 1.04))

    assert _timings(clean_words(words, 1.0)) == [("ice", 1.0, 1.0)]


def test_elevenlabs_clean_words_refuses_a_word_far_past_the_audio() -> None:
    words = _words(("ice", 0.5, 1.5))

    with pytest.raises(ValueError, match="after the audio ends"):
        clean_words(words, 1.0)


def test_elevenlabs_clean_words_refuses_a_word_ending_before_it_starts() -> None:
    with pytest.raises(ValueError, match="before it starts"):
        clean_words(_words(("ice", 0.5, 0.4)), 1.0)


def test_elevenlabs_clean_words_refuses_an_alignment_without_words() -> None:
    with pytest.raises(ValueError, match="no words"):
        clean_words(_words((" ", 0.0, 0.1)), 1.0)


@pytest.mark.parametrize("duration", [1.0004, 12.3456, 0.0005, 1.001])
def test_elevenlabs_clean_words_never_rounds_a_word_past_the_audio(duration: float) -> None:
    words = _words(("ice", 0.0, duration))

    [word] = clean_words(words, duration)

    assert word.end_s <= duration
