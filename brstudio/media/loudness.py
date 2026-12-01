"""Measuring an audio file's loudness (EBU R128) with FFmpeg, for the music gate.

FFmpeg's `loudnorm` filter, run as a measurement pass, prints a JSON report of the input's
integrated loudness and true peak on stderr. It's the same first pass the master's two-pass
loudness normalization uses, so a bed and the final mix are measured the same way.
"""

import json
import math
from pathlib import Path

from brstudio.contracts.music import MIN_LEVEL_DB, Loudness
from brstudio.errors import MediaProbeError
from brstudio.media.tools import run_media_tool

_REPORT_START = "[Parsed_loudnorm_"


async def measure_loudness(path: Path, ffmpeg: str = "ffmpeg") -> Loudness:
    """The file's integrated loudness and true peak.

    Raises MediaToolMissingError without FFmpeg, MediaProbeError for a file it can't measure.
    """
    args = [
        ffmpeg,
        *("-nostdin", "-hide_banner", "-i", str(path)),
        *("-af", "loudnorm=print_format=json", "-f", "null", "-"),
    ]
    _, stderr = await run_media_tool(args, str(path))
    try:
        return parse_loudnorm(stderr)
    except ValueError as error:
        raise MediaProbeError(f"{ffmpeg} couldn't measure {path}: {error}") from error


def parse_loudnorm(stderr: bytes) -> Loudness:
    """The loudness in `loudnorm`'s JSON report. Raises ValueError when there's no usable one."""
    text = stderr.decode("utf-8", "replace")
    marker = text.rfind(_REPORT_START)
    start = text.find("{", marker) if marker >= 0 else -1
    end = text.find("}", start)
    if start < 0 or end < 0:
        raise ValueError("no loudness report in FFmpeg's output")
    report = json.loads(text[start : end + 1])
    return Loudness(
        integrated_lufs=_level(report, "input_i"), true_peak_dbtp=_level(report, "input_tp")
    )


def _level(report: dict[str, object], key: str) -> float:
    """A level from the report, floored at MIN_LEVEL_DB (silence reads "-inf")."""
    try:
        value = float(str(report[key]))
    except (KeyError, ValueError) as error:
        raise ValueError(f"no {key} in the loudness report") from error
    if math.isnan(value):
        raise ValueError(f"{key} isn't a number in the loudness report")
    return max(MIN_LEVEL_DB, value)
