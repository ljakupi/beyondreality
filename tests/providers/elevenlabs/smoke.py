"""What the ElevenLabs live smoke tests ask for, shared with the tests that replay them."""

from typing import Final

SPEECH_CASSETTE: Final = "speak_and_align.yaml"
SOUND_CASSETTE: Final = "music_and_sfx.yaml"
TEXT: Final = "Saturn's rings are mostly water ice."
MUSIC_PROMPT: Final = "Slow ambient synth pads, a sense of awe, no drums."
SFX_PROMPT: Final = "A deep spacecraft engine rumble."
MUSIC_SECONDS: Final = 3.0  # the API's minimum
SFX_SECONDS: Final = 1.0
