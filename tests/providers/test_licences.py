import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.config.models import Provider
from brstudio.db.models import Licence, ProviderName
from brstudio.errors import LicenceError
from brstudio.providers.licences import LicenceRecorder, LicenceTerms

pytestmark = pytest.mark.integration

TERMS = LicenceTerms(
    provider=Provider.HIGGSFIELD,
    terms_url="https://example.test/terms",
    terms_version="2026-11-01",
    commercial_ok=True,
)


async def _count(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count()).select_from(Licence)) or 0)


async def test_licence_recorder_capture_saves_the_terms(db_session: AsyncSession) -> None:
    licence = await LicenceRecorder(db_session).capture(TERMS)

    assert (
        licence.provider,
        licence.terms_url,
        licence.terms_version,
        licence.commercial_ok,
    ) == (ProviderName.HIGGSFIELD, "https://example.test/terms", "2026-11-01", True)
    assert licence.captured_at.tzinfo is not None


async def test_licence_recorder_capture_reuses_the_row_for_the_same_terms(
    db_session: AsyncSession,
) -> None:
    recorder = LicenceRecorder(db_session)

    first = await recorder.capture(TERMS)
    second = await recorder.capture(TERMS)

    assert (first.id, await _count(db_session)) == (second.id, 1)


async def test_licence_recorder_capture_adds_a_row_for_a_new_terms_version(
    db_session: AsyncSession,
) -> None:
    recorder = LicenceRecorder(db_session)
    await recorder.capture(TERMS)

    await recorder.capture(
        LicenceTerms(TERMS.provider, TERMS.terms_url, "2027-01-01", TERMS.commercial_ok)
    )

    assert await _count(db_session) == 2


async def test_licence_recorder_capture_refuses_terms_that_contradict_the_recorded_ones(
    db_session: AsyncSession,
) -> None:
    recorder = LicenceRecorder(db_session)
    await recorder.capture(TERMS)

    with pytest.raises(LicenceError, match="commercial"):
        await recorder.capture(
            LicenceTerms(TERMS.provider, TERMS.terms_url, TERMS.terms_version, False)
        )


@pytest.mark.parametrize(
    ("url", "version", "constraint"),
    [
        ("http://example.test/terms", "v1", "ck_licences_terms_url_https"),
        ("https://example.test/terms", "  ", "ck_licences_terms_version_not_blank"),
    ],
)
async def test_licences_table_rejects_bad_terms(
    db_session: AsyncSession, url: str, version: str, constraint: str
) -> None:
    db_session.add(
        Licence(
            provider=ProviderName.OPENAI, terms_url=url, terms_version=version, commercial_ok=True
        )
    )

    with pytest.raises(IntegrityError, match=constraint):
        await db_session.flush()
