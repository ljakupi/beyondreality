"""The Higgsfield live smoke run, replayed offline from its recording (`make smoke-live`).

The recording keeps every JSON exchange, but its still and clip are tiny stand-ins
(`tests/providers/cassettes.py`), so a fake FFprobe reports the sizes the real ones had. It runs on
the models the recording was made with, which models.yaml may no longer name (`recorded.py`).
"""

from pathlib import Path

from brstudio.config.models import load_models
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.probe import MediaInfo
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import CASSETTES, live_cassette_vcr
from tests.providers.higgsfield import smoke
from tests.providers.higgsfield.harness import PRODUCTION, FakeProbe, Harness
from tests.providers.higgsfield.recorded import recorded_registry

REPLAY = live_cassette_vcr("higgsfield", serializer="yaml")
RECORDING = CASSETTES / "higgsfield" / "live" / smoke.GENERATE_CASSETTE
STILL = MediaInfo(smoke.WIDTH, smoke.HEIGHT, None)
CLIP = MediaInfo(1280, 720, float(smoke.CLIP_SECONDS))


async def test_recorded_higgsfield_still_and_clip_replay_offline(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring)
    harness.config = HiggsfieldConfig(registry=recorded_registry(load_models(), RECORDING))

    with REPLAY.use_cassette(smoke.GENERATE_CASSETTE):
        still, clip = await smoke.still_and_clip(
            harness.image(probe=FakeProbe(STILL)),
            harness.video(probe=FakeProbe(CLIP)),
            PRODUCTION,
        )

    smoke.check(still, clip)
