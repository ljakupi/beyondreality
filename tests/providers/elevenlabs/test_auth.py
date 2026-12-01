import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.config.secrets import Secret
from brstudio.doctor.base import Status
from brstudio.errors import ProviderRequestError
from brstudio.providers.elevenlabs.auth import PROBE_VOICE_ID, ElevenLabsAuthProbe
from tests.providers.auth_harness import Answer, Router, refused, sender

KEY = Secret("el-test-not-a-real-key")
USER = {
    "user_id": "u1",
    "subscription": {"tier": "creator", "character_count": 12000, "character_limit": 100000},
}
TTS = f"/v1/text-to-speech/{PROBE_VOICE_ID}"
# What each probe got from a key holding every permission (recorded 2026-12-01, trimmed).
ALLOWED: dict[tuple[str, str], Answer] = {
    ("GET", "/v1/user"): httpx.Response(200, json=USER),
    ("POST", TTS): refused(
        404,
        {"detail": {"type": "not_found", "code": "voice_not_found", "status": "voice_not_found"}},
    ),
    ("POST", "/v1/forced-alignment"): refused(
        400,
        {
            "detail": {
                "type": "validation_error",
                "code": "invalid_audio",
                "status": "invalid_content",
            }
        },
    ),
    ("POST", "/v1/music"): refused(
        422, {"detail": [{"type": "greater_than_equal", "loc": ["body", "music_length_ms"]}]}
    ),
    ("POST", "/v1/sound-generation"): refused(
        400, {"detail": {"status": "invalid_generation_settings"}}
    ),
}
# A key without a permission (recorded for User, on GET /user).
MISSING = refused(
    401,
    {
        "detail": {
            "type": "authentication_error",
            "code": "unauthorized",
            "message": "The API key you used is missing the permission user_read to execute this "
            "operation.",
            "status": "missing_permissions",
        }
    },
)
INSUFFICIENT = refused(
    403, {"detail": {"type": "authorization_error", "code": "insufficient_permissions"}}
)


async def _probe(answers: dict[tuple[str, str], Answer]) -> tuple[Router, Status, str]:
    router = Router(answers)
    finding = await ElevenLabsAuthProbe()(sender(router, Provider.ELEVENLABS), KEY)
    return router, finding.status, finding.detail


async def test_elevenlabs_probe_passes_a_key_with_every_permission() -> None:
    _, status, detail = await _probe(ALLOWED)

    assert (status, detail) == (
        Status.OK,
        "key works; Text to Speech, Forced Alignment, Music and Sound Effects allowed; "
        "creator plan, 12,000 of 100,000 credits used",
    )


async def test_elevenlabs_probe_sends_the_key_on_every_request() -> None:
    router, _, _ = await _probe(ALLOWED)

    assert {r.headers["xi-api-key"] for r in router.requests} == {KEY.reveal()}


@pytest.mark.parametrize(
    ("path", "label"),
    [
        (("POST", TTS), "Text to Speech"),
        (("POST", "/v1/forced-alignment"), "Forced Alignment"),
        (("POST", "/v1/music"), "Music"),
        (("POST", "/v1/sound-generation"), "Sound Effects"),
    ],
)
async def test_elevenlabs_probe_fails_naming_a_missing_permission(
    path: tuple[str, str], label: str
) -> None:
    _, status, detail = await _probe({**ALLOWED, path: MISSING})

    assert (status, detail) == (Status.FAIL, f"the key works, but lacks: {label}")


async def test_elevenlabs_probe_reads_the_documented_insufficient_permissions_code() -> None:
    _, status, detail = await _probe({**ALLOWED, ("POST", "/v1/music"): INSUFFICIENT})

    assert (status, detail) == (Status.FAIL, "the key works, but lacks: Music")


async def test_elevenlabs_probe_passes_a_key_without_the_user_permission() -> None:
    _, status, detail = await _probe({**ALLOWED, ("GET", "/v1/user"): MISSING})

    assert status is Status.OK
    assert detail.endswith("plan usage hidden (no User permission)")


async def test_elevenlabs_probe_lets_an_invalid_key_through_to_the_check() -> None:
    invalid = refused(401, {"detail": {"status": "invalid_api_key", "message": "Invalid API key"}})
    router = Router({**ALLOWED, ("GET", "/v1/user"): invalid})

    with pytest.raises(ProviderRequestError):
        await ElevenLabsAuthProbe()(sender(router, Provider.ELEVENLABS), KEY)

    assert router.paths() == ["GET /v1/user"]


async def test_elevenlabs_probe_asks_for_nothing_that_could_be_generated() -> None:
    router, _, _ = await _probe(ALLOWED)

    bodies = {r.url.path: r.content for r in router.requests}
    assert b'"music_length_ms":1' in bodies["/v1/music"]
    assert b'"duration_seconds":0.01' in bodies["/v1/sound-generation"]
    assert b"not audio" in bodies["/v1/forced-alignment"]


async def test_elevenlabs_probe_warns_when_a_probe_is_accepted() -> None:
    _, status, detail = await _probe({**ALLOWED, ("POST", "/v1/music"): httpx.Response(200)})

    assert status is Status.WARN
    assert detail.startswith("the Music probe was accepted")
