import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import AuditEvent, LedgerBase, PrimaryBase, Proposal, Vote
from tanos.policy import ADMINISTRATOR
from tanos.services import create_draft


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def draft(sessions):
    return await create_draft(
        sessions,
        guild_id=1,
        actor_id=2,
        roles={ADMINISTRATOR},
        area="security",
        title="Title",
        body="Body",
    )


async def test_draft_and_audit_atomic(sessions):
    await draft(sessions)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 1
        assert await session.scalar(select(func.count()).select_from(AuditEvent)) == 1


async def test_audit_failure_rolls_back_draft(sessions):
    def fail(*args):
        raise RuntimeError("injected audit failure")

    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError):
            await draft(sessions)
    finally:
        event.remove(AuditEvent, "before_insert", fail)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 0


async def test_one_vote_per_user(sessions):
    proposal_id = await draft(sessions)
    async with sessions.begin() as session:
        session.add(Vote(proposal_id=proposal_id, voter_id=3, choice="yes"))
    with pytest.raises(IntegrityError):
        async with sessions.begin() as session:
            session.add(Vote(proposal_id=proposal_id, voter_id=3, choice="no"))
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 1


async def test_permission_denial_has_no_write(sessions):
    with pytest.raises(PermissionError):
        await create_draft(
            sessions,
            guild_id=1,
            actor_id=2,
            roles=set(),
            area="security",
            title="Title",
            body="Body",
        )
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 0


def test_ledger_metadata_is_independent():
    assert set(LedgerBase.metadata.tables) == {"publications", "publication_deliveries"}
    assert "publications" not in PrimaryBase.metadata.tables
    assert not LedgerBase.metadata.tables["publications"].foreign_keys
