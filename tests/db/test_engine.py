import pytest
from sqlalchemy import URL, select

from brstudio.db.engine import create_db_engine, session_factory
from brstudio.db.models import Idea, Pillar

pytestmark = pytest.mark.integration


async def test_session_factory_commits_and_reads_back(fresh_database_migrated: URL) -> None:
    engine = create_db_engine(fresh_database_migrated)
    sessions = session_factory(engine)
    try:
        async with sessions() as session:
            session.add(Idea(title="Rings", pillar=Pillar.SCIENCE))
            await session.commit()
        async with sessions() as session:
            titles = (await session.scalars(select(Idea.title))).all()
    finally:
        await engine.dispose()

    assert titles == ["Rings"]
