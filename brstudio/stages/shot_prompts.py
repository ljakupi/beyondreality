"""The prompts a shot's still and clip are made from, built from the storyboard and the look.

The storyboard writes each shot's subject (`prompt`) and its `motion`; code adds what's the same
for every shot: the look's lead-in at the front of the still (#139), the atmosphere, the film's
style, the camera move and the shot's exclusions (#123). Neither the image nor the video model
takes a negative prompt, so exclusions go in the text as "Must not appear: …".
"""

from brstudio.contracts.storyboard import CameraMove, Shot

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


def keyframe_prompt(shot: Shot, *, lead_in: str, style: str) -> str:
    """The still: the look's lead-in, what the shot shows, its mood and light, the film's style
    and what must not appear. The lead-in is added here, not written by the storyboard model, so
    its words don't count toward the shot's word limit (#139)."""
    parts = [
        lead_in.strip(),
        shot.prompt.strip(),
        f"Atmosphere: {sentence(shot.atmosphere)}",
        sentence(style),
    ]
    return " ".join([*parts, *exclusions(shot)])


def clip_prompt(shot: Shot) -> str:
    """How the clip moves: the shot's motion and the camera's, and what must not appear. The
    keyframe already shows the scene; describing it again let the video model invent motion of
    its own (#123)."""
    parts = [shot.motion.strip(), f"Camera: {CAMERA[shot.camera_move]}."]
    return " ".join([*parts, *exclusions(shot)])


def exclusions(shot: Shot) -> list[str]:
    """The shot's "Must not appear" sentence, or nothing when it names none."""
    if shot.negative_prompt is None:
        return []
    return [f"Must not appear: {sentence(shot.negative_prompt)}"]


def sentence(text: str) -> str:
    """`text` stripped and ending in one full stop."""
    return text.strip().rstrip(".") + "."
