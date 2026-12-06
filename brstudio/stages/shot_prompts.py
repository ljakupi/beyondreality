"""The prompts a shot's still and clip are made from, built from the storyboard and the look.

The storyboard writes each shot's subject (`prompt`) and its `motion`; code adds what's the same
for every shot: the look's lead-in at the front of the still (#139), the atmosphere, the film's
style, the camera move and the shot's exclusions (#123). Neither the image nor the video model
takes a negative prompt, so exclusions go in the text as "Must not appear: …".

A subject that recurs across shots gets a reference still of its own, made from its visual note
(`reference_prompt`), and each shot showing it names that image (#158).
"""

from collections.abc import Sequence

from brstudio.contracts.storyboard import CameraMove, Shot, VisualNote

CAMERA = {
    CameraMove.STATIC: "locked-off camera, no camera movement",
    CameraMove.PUSH_IN: "slow push in",
    CameraMove.PULL_OUT: "slow pull out",
    CameraMove.PAN_LEFT: "slow pan left",
    CameraMove.PAN_RIGHT: "slow pan right",
    CameraMove.TILT_UP: "slow tilt up",
    CameraMove.TILT_DOWN: "slow tilt down",
    CameraMove.ORBIT: "slow orbit around the subject",
    CameraMove.TRACKING: "tracking shot following the subject",
}


# How a subject's reference still frames it: the subject alone, so only its look carries over,
# and once: in #0016 a wide frame without "once" drew the subject twice, side by side.
ALONE = (
    "Shown once, whole and centred, a single instance in a three-quarter view against a plain, "
    "softly lit neutral backdrop, nothing else in the frame."
)
COPIES = "a second copy, twin or repeat of the subject"


def keyframe_prompt(
    shot: Shot,
    *,
    lead_in: str,
    style: str,
    keep: Sequence[tuple[str, int]] = (),
    avoid: str | None = None,
) -> str:
    """The still: the look's lead-in, what the shot shows, the subjects to keep identical to
    their reference images, its mood and light, the film's style and what must not appear. The
    lead-in is added here, not written by the storyboard model, so its words don't count toward
    the shot's word limit (#139). `keep` pairs each subject with its `@image_N` number (#158);
    `avoid` is the look's own exclusions, after the shot's (#157)."""
    parts = [
        lead_in.strip(),
        shot.prompt.strip(),
        *(keep_identical(subject, number) for subject, number in keep),
        f"Atmosphere: {sentence(shot.atmosphere)}",
        sentence(style),
    ]
    return " ".join([*parts, *_must_not_appear(shot.negative_prompt, avoid)])


def keep_identical(subject: str, number: int) -> str:
    """The sentences that hold `subject` to its reference still, sent as `@image_{number}`.

    The reference still shows the subject whole, but a shot may show only part of it, a hand
    or the feet. The second sentence keeps the reference from adding the rest of it elsewhere
    in the frame, such as the whole person standing behind their own giant hand (#168). The
    third keeps the shot's own view: without it the image model copies the reference's pose
    and framing, as a leaf asked for edge-on came back in its reference's face-on pose (#172)."""
    named = _mid_sentence(subject)
    return (
        f"Keep {named} identical to @image_{number}: the same shape, proportions, "
        "colours, markings, and any face, hair or clothing. "
        f"Show only as much of {named} as this shot describes, "
        f"and nothing more of {named} anywhere else in the frame. "
        "Follow this shot's own angle, pose, position and framing, "
        f"not those of @image_{number}."
    )


def _mid_sentence(subject: str) -> str:
    """`subject` as it reads inside a sentence: a leading "The", "A" or "An" lowercased."""
    first, _, rest = subject.strip().partition(" ")
    return f"{first.lower()} {rest}" if rest and first in {"The", "A", "An"} else subject.strip()


def reference_prompt(
    note: VisualNote, *, lead_in: str, style: str, avoid: str | None = None
) -> str:
    """A recurring subject's reference still: the look's lead-in, the subject as its visual
    note describes it, shown once and alone, the film's style, then what must not appear (a
    copy of the subject, the note's pitfalls and the look's `avoid`). Built from the note
    alone, so it holds nothing about any one topic (ADR 0034)."""
    subject = f"{note.subject.strip()}: {sentence(note.appearance)}"
    excluded = _must_not_appear(f"{COPIES}, {note.pitfalls}", avoid)
    return " ".join([lead_in.strip(), subject, ALONE, sentence(style), *excluded])


def clip_prompt(shot: Shot) -> str:
    """How the clip moves: the shot's motion and the camera's, and what must not appear. The
    keyframe already shows the scene; describing it again let the video model invent motion of
    its own (#123)."""
    parts = [shot.motion.strip(), f"Camera: {CAMERA[shot.camera_move]}."]
    return " ".join([*parts, *exclusions(shot)])


def exclusions(shot: Shot) -> list[str]:
    """The shot's "Must not appear" sentence, or nothing when it names none."""
    return _must_not_appear(shot.negative_prompt)


def _must_not_appear(*lists: str | None) -> list[str]:
    """One "Must not appear" sentence joining the lists given, in order, or nothing when none
    names anything."""
    named = [text.strip().rstrip(".,; ") for text in lists if text and text.strip(" .,;")]
    return [f"Must not appear: {', '.join(named)}."] if named else []


def sentence(text: str) -> str:
    """`text` stripped and ending in one full stop."""
    return text.strip().rstrip(".") + "."
