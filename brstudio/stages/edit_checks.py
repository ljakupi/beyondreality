"""Gate 10's checks: every file the edit plan names is there with its hash, and every crossfade
has the source it needs after its outgoing clip (ADR 0009).

The contract already checks what it can see on its own (a contiguous picture, transitions shorter
than their clips, the incoming clip's handle). These checks need the files: the production folder
for the media and alignments, the repository for the LUT, and each clip's source length as the
visuals stage measured it.
"""

from collections.abc import Iterator, Mapping
from pathlib import Path

from brstudio.contracts.base import TIME_TOLERANCE_S, FileRef
from brstudio.contracts.edit_plan import EditPlan, TransitionType
from brstudio.errors import LibraryError
from brstudio.hashing import sha256_file
from brstudio.library import safe_relative_path
from brstudio.stages.visual_checks import LENGTH_TOLERANCE_S


def find_problems(
    plan: EditPlan, folder: Path, repo_root: Path, source_lengths: Mapping[str, float]
) -> tuple[str, ...]:
    """Everything gate 10 finds wrong with `plan`, as one line each."""
    problems = [
        problem
        for label, ref in plan_files(plan)
        if (problem := file_problem(folder, label, ref)) is not None
    ]
    lut = plan.brand.lut
    lut_ref = FileRef(path=lut.path, sha256=lut.sha256)
    if (problem := file_problem(repo_root, "the LUT", lut_ref)) is not None:
        problems.append(problem)
    problems.extend(source_problems(plan, source_lengths))
    return tuple(problems)


def plan_files(plan: EditPlan) -> Iterator[tuple[str, FileRef]]:
    """Every production file the plan names, with what it is (the LUT aside)."""
    tracks = plan.tracks
    for clip in tracks.v1:
        yield f"clip {clip.id!r}", clip.asset
    for n, voice in enumerate(tracks.a1_narration, start=1):
        yield f"narration clip {n}", voice.asset
        yield f"narration clip {n}'s alignment", voice.alignment
    for n, bed in enumerate(tracks.a2_music, start=1):
        yield f"music clip {n}", bed.asset
    for n, effect in enumerate(tracks.a3_sfx, start=1):
        yield f"sfx clip {n}", effect.asset
    yield "the captions' alignment", plan.captions.source


def file_problem(root: Path, label: str, ref: FileRef) -> str | None:
    """Why `ref` isn't usable under `root` (missing, or other bytes), or None if it is."""
    try:
        path = root / safe_relative_path(ref.path)
    except LibraryError as error:
        return f"{label}: {error}"
    if not path.is_file():
        return f"{label}: {ref.path} is missing"
    actual = sha256_file(path)
    if actual != ref.sha256:
        return (
            f"{label}: {ref.path} no longer matches its recorded SHA-256 "
            f"({ref.sha256[:12]}…, now {actual[:12]}…)"
        )
    return None


def source_problems(plan: EditPlan, source_lengths: Mapping[str, float]) -> list[str]:
    """Each clip that runs past the end of its file, and each crossfade whose outgoing clip has
    less than half the crossfade of source after `out_s`. `source_lengths` maps each clip
    file's path to its length in seconds, as visuals measured it."""
    problems = []
    for clip in plan.tracks.v1:
        length = source_lengths.get(clip.asset.path)
        if length is None:
            problems.append(f"clip {clip.id!r}: {clip.asset.path} isn't a clip visuals made")
            continue
        if clip.out_s > length + LENGTH_TOLERANCE_S:
            problems.append(
                f"clip {clip.id!r} ends at out_s {clip.out_s:g} s, past the end of "
                f"{clip.asset.path} ({length:g} s long)"
            )
        transition = clip.transition_out
        if transition is None or transition.type is not TransitionType.CROSSFADE:
            continue
        needed, after = transition.duration_s / 2, length - clip.out_s
        if after < needed - TIME_TOLERANCE_S:
            problems.append(
                f"crossfade after clip {clip.id!r} needs {needed:g} s of its source after out_s "
                f"{clip.out_s:g} s, but {clip.asset.path} has {max(after, 0.0):g} s "
                f"({length:g} s long)"
            )
    return problems
