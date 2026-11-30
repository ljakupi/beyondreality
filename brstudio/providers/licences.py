"""The licence recorder: captures a provider's terms into `licences` for each generated asset."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.config.models import Provider
from brstudio.db.models import Licence, ProviderName
from brstudio.errors import LicenceError
from brstudio.logging import get_logger


@dataclass(frozen=True, slots=True)
class LicenceTerms:
    """A provider's terms as an adapter states them: where they are, which version, and
    whether they allow commercial use of the output."""

    provider: Provider
    terms_url: str
    terms_version: str
    commercial_ok: bool


class LicenceRecorder:
    """Writes `licences` rows in the caller's session; the caller commits, with its asset."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def capture(self, terms: LicenceTerms) -> Licence:
        """The row for these terms, created the first time they're seen.

        Concurrent captures of the same terms share one row. Terms that disagree with the
        recorded row on commercial use raise LicenceError: a changed policy needs a new version.
        """
        provider = ProviderName(terms.provider.value)
        await self._session.execute(
            insert(Licence)
            .values(
                provider=provider,
                terms_url=terms.terms_url,
                terms_version=terms.terms_version,
                commercial_ok=terms.commercial_ok,
            )
            .on_conflict_do_nothing(constraint="uq_licences_terms")
        )
        licence = await self._session.scalar(
            select(Licence).where(
                Licence.provider == provider,
                Licence.terms_url == terms.terms_url,
                Licence.terms_version == terms.terms_version,
            )
        )
        if licence is None:  # the insert either wrote it or found it
            raise LicenceError(f"licence for {terms} vanished while it was being captured")
        if licence.commercial_ok != terms.commercial_ok:
            raise LicenceError(
                f"{provider.value} terms {terms.terms_version} at {terms.terms_url} are recorded "
                f"with commercial_ok={licence.commercial_ok}, not {terms.commercial_ok}"
            )
        get_logger().debug("licence.captured", licence_id=licence.id, provider=provider.value)
        return licence
