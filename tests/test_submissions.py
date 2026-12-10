from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import AuditEvent, PrimaryBase, Proposal, ProposalPost
from tanos.policy import ADMINISTRATOR, OVERWATCH
from tanos.submissions import deliver, submit


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def submit_one(sessions, **overrides):
    values = {
        "request_id": 10,
        "guild_id": 1,
        "actor_id": 2,
        "roles": {ADMINISTRATOR},
        "area": "security",
        "title": "Title",
        "body": "Body",
        "channel_id": 20,
        "proposal_type": "Motion",
    }
    values.update(overrides)
    return await submit(sessions, **values)


async def test_submission_replay_and_one_delivery(sessions):
    first = await submit_one(sessions)
    assert await submit_one(sessions) == first
    send = AsyncMock(return_value=30)
    receipt = await deliver(sessions, first, send)
    assert receipt.state == "posted" and receipt.message_id == 30
    await deliver(sessions, first, send)
    send.assert_awaited_once()
    async with sessions() as session:
        proposal = await session.get(Proposal, first)
        assert proposal.motion_number == 1
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 1
        assert await session.scalar(select(func.count()).select_from(ProposalPost)) == 1
        assert await session.scalar(select(func.count()).select_from(AuditEvent)) == 2


async def test_motion_numbers_increment(sessions):
    first = await submit_one(sessions)
    second = await submit_one(sessions, request_id=11)
    async with sessions() as session:
        assert (await session.get(Proposal, first)).motion_number == 1
        assert (await session.get(Proposal, second)).motion_number == 2


async def test_type_numbering_and_role_snapshot_and_links(sessions):
    motion = await submit_one(sessions)
    law = await submit_one(
        sessions, request_id=11, proposal_type="Law", links="https://example.com/evidence"
    )
    async with sessions() as session:
        assert (await session.get(Proposal, motion)).motion_number == 1
        proposal = await session.get(Proposal, law)
        assert proposal.proposal_type == "law" and proposal.motion_number == 1
        assert proposal.role_ids == [ADMINISTRATOR]
        assert proposal.attachment_links == ["https://example.com/evidence"]


async def test_type_required_and_unsafe_link_rejected_before_write(sessions):
    for changes in ({"proposal_type": ""}, {"links": "http://example.com"}):
        with pytest.raises(ValueError):
            await submit_one(sessions, **changes)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 0


async def test_ambiguous_delivery_never_retried(sessions):
    proposal_id = await submit_one(sessions)
    send = AsyncMock(side_effect=TimeoutError("ambiguous"))
    assert (await deliver(sessions, proposal_id, send)).state == "uncertain"
    assert (await deliver(sessions, proposal_id, send)).state == "uncertain"
    send.assert_awaited_once()


async def test_crashed_claim_never_retried(sessions):
    proposal_id = await submit_one(sessions)
    async with sessions.begin() as session:
        receipt = await session.get(ProposalPost, proposal_id)
        receipt.state = "sending"
    send = AsyncMock()
    assert (await deliver(sessions, proposal_id, send)).state == "sending"
    send.assert_not_awaited()


async def test_audit_failure_rolls_back_submission_and_receipt(sessions):
    def fail(*args):
        raise RuntimeError("injected")

    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError):
            await submit_one(sessions)
    finally:
        event.remove(AuditEvent, "before_insert", fail)
    async with sessions() as session:
        for model in (Proposal, ProposalPost, AuditEvent):
            assert await session.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize(
    "overrides,error",
    [
        ({"roles": set()}, PermissionError),
        ({"area": "main_boa"}, ValueError),
        ({"title": " "}, ValueError),
        ({"body": "x" * 4001}, ValueError),
        ({"area": "class_x", "roles": set()}, PermissionError),
    ],
)
async def test_rejected_submission_no_write(sessions, overrides, error):
    with pytest.raises(error):
        await submit_one(sessions, **overrides)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Proposal)) == 0


@pytest.mark.parametrize("role", [OVERWATCH, ADMINISTRATOR])
async def test_class_x_overwatch_and_administrator_can_submit(sessions, role):
    assert await submit_one(sessions, area="class_x", roles={role})
