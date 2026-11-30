"""`br demo`: run every fake provider once and keep what it made, for $0 and with no network.

Each run gets its own numbered folder, `library/_demos/NNNN-offline-demo/`, with readable
files linked from the shared cache and a `manifest.json` that lists them with their hashes.
"""

import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from brstudio.config.settings import Settings
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Storyboard
from brstudio.hashing import sha256_file
from brstudio.library import create_numbered_folder, link_into
from brstudio.providers.base import (
    AlignRequest,
    GeneratedMedia,
    ImageRequest,
    Message,
    Providers,
    SoundRequest,
    SpeechRequest,
    TextRequest,
    VideoRequest,
)
from brstudio.providers.factory import REAL_ADAPTERS, RealAdapters, build_providers

DEMOS_DIR = "_demos"
DEMO_SLUG = "offline-demo"
NARRATION = "What if Earth had rings like Saturn, glowing across the night sky?"
DEMO_FILES = (
    "text.txt",
    "script.json",
    "storyboard.json",
    "alignment.json",
    "audio/narration.wav",
    "audio/music.wav",
    "audio/sfx.wav",
    "images/keyframe.png",
    "video/clip.mp4",
    "manifest.json",
)


@dataclass(frozen=True, slots=True)
class DemoResult:
    """Where the demo wrote its files."""

    folder: Path
    files: tuple[Path, ...]


async def run_offline_demo(settings: Settings, *, real: RealAdapters = REAL_ADAPTERS) -> DemoResult:
    """Run each fake provider once and save the results; always offline, whatever the settings.

    `real` is only there so a test can prove the real adapters are never built.
    """
    offline = settings.model_copy(update={"offline": True})
    providers = build_providers(offline, real=real)
    media = await _make_media(providers)  # before the folder, so a failure leaves no empty one
    folder = create_numbered_folder(offline.library_root / DEMOS_DIR, DEMO_SLUG)
    try:
        await _write_documents(providers, folder, media["audio/narration.wav"])
        for name, item in media.items():
            link_into(item.path, folder / name)
        files = [folder / name for name in DEMO_FILES if name != "manifest.json"]
        manifest = folder / "manifest.json"
        _write(manifest, json.dumps(_manifest(folder, files), indent=2))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return DemoResult(folder, (*files, manifest))


async def _make_media(providers: Providers) -> dict[str, GeneratedMedia]:
    speech = await providers.speech.synthesize(SpeechRequest("narrator", NARRATION, "demo"))
    return {
        "audio/narration.wav": speech,
        "audio/music.wav": await providers.music.compose(SoundRequest("music", "ambient", 8.0)),
        "audio/sfx.wav": await providers.sfx.generate(SoundRequest("sfx", "whoosh", 1.5)),
        "images/keyframe.png": await providers.image.generate(
            ImageRequest("keyframe", "rings at dusk", 1920, 1080)
        ),
        "video/clip.mp4": await providers.video.generate(
            VideoRequest("motion_video", "rings at dusk", 5.0)
        ),
    }


async def _write_documents(providers: Providers, folder: Path, narration: GeneratedMedia) -> None:
    """The text outputs: free text, a script, a storyboard and the narration's word timings."""
    ask = TextRequest("script_writer", (Message("user", "Write a teaser about rings"),))
    _write(folder / "text.txt", (await providers.text.generate(ask)).text)
    for name, schema in (("script.json", Script), ("storyboard.json", Storyboard)):
        value = (await providers.text.generate_structured(ask, schema)).value
        _write(folder / name, value.model_dump_json(indent=2))
    words = await providers.aligner.align(AlignRequest("aligner", narration.path, NARRATION))
    timings = [{"text": w.text, "start_s": w.start_s, "end_s": w.end_s} for w in words.words]
    alignment = {"audio": "audio/narration.wav", "words": timings}
    _write(folder / "alignment.json", json.dumps(alignment, indent=2))


def _write(path: Path, text: str) -> None:
    path.write_text(text + "\n", encoding="utf-8")


def _manifest(folder: Path, files: list[Path]) -> dict[str, object]:
    return {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "offline": True,
        "total_cost_usd": str(Decimal(0)),
        "files": [
            {"path": str(path.relative_to(folder)), "sha256": sha256_file(path)} for path in files
        ],
    }
