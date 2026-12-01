from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import Production
from brstudio.store.productions import NewProduction, create_production


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    return tmp_path / "library"


@pytest.fixture
async def production(db_session: AsyncSession, library_root: Path) -> Production:
    """A production with its folder, `library_root/0001-rings/`."""
    return await create_production(
        db_session, library_root, NewProduction("Rings", 1.5, slug="rings")
    )
