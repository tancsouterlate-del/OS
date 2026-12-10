from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.config import load_areas
from tanos.models import Ballot, PrimaryBase, Proposal, ProposalPost, Transition, Vote
from tanos.policy import REPRESENTATIVE
from tanos.transitions import get_job, plan_transition, process_transition
from tanos.voting import apply_ballot
from tanos.voting_ui import VotingController, refreshable_posts


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def closed(sessions, result="passed", area="security", proposal_type="motion"):
    async with sessions.begin() as session:
        proposal = Proposal(
            guild_id=1,
            area=area,
            origin_area=area,
            author_id=2,
            title="Title",
            body="Body",
            status=result,
            proposal_type=proposal_type,
            motion_number=1,
        )
        session.add(proposal)
        await session.flush()
        session.add(
            ProposalPost(
                proposal_id=proposal.id, request_id=10, channel_id=20, message_id=30, state="posted"
            )
        )
        session.add(
            Ballot(
                proposal_id=proposal.id,
                required_ids=[2],
                approve_count=1 if result == "passed" else 0,
                reject_count=1 if result == "failed" else 0,
                closed_at=datetime.now(UTC),
            )
        )
        session.add(
            Vote(proposal_id=proposal.id, voter_id=2, choice="yes" if result == "passed" else "no")
        )
    return await plan_transition(sessions, proposal.id, load_areas("config/areas.json"))


def actions():
    return {
        "preflight": AsyncMock(),
        "send_storage": AsyncMock(return_value=40),
        "send_next": AsyncMock(return_value=50),
        "delete_original": AsyncMock(),
    }


async def test_pass_archives_forwards_and_then_deletes_and_preserves_stage_votes(sessions):
    job = await closed(sessions)
    calls = actions()
    result = await process_transition(sessions, job.id, **calls)
    assert result.storage_state == result.next_state == "posted" and result.deleted
    async with sessions() as session:
        proposal = await session.get(Proposal, job.proposal_id)
        assert (
            proposal.area == "main_boa"
            and proposal.origin_area == "security"
            and proposal.status == "submitted"
        )
        ballot = await session.get(Ballot, proposal.id)
        assert ballot.approve_count == ballot.reject_count == 0 and ballot.closed_at is None
        receipt = await session.get(ProposalPost, proposal.id)
        assert receipt.message_id == 50
    main_vote = await apply_ballot(
        sessions,
        job.proposal_id,
        1,
        {2: {REPRESENTATIVE}},
        actor_id=2,
        choice="no",
        channel_id=job.next_channel_id,
        message_id=50,
    )
    assert main_vote.approve_count == 0 and main_vote.reject_count == 1 and main_vote.closed_at
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 2
        assert (await session.get(Proposal, job.proposal_id)).status == "failed"
    assert (await get_job(sessions, job.id)).snapshot["status"] == "passed"


async def test_failed_department_stores_and_stops(sessions):
    job = await closed(sessions, result="failed")
    calls = actions()
    result = await process_transition(sessions, job.id, **calls)
    assert result.next_state == "skipped" and result.deleted
    calls["send_next"].assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(Proposal, job.proposal_id)).area == "security"


async def test_archived_original_is_not_refreshed_even_with_legacy_dirty_marker(sessions):
    job = await closed(sessions, result="failed")
    await process_transition(sessions, job.id, **actions())
    async with sessions.begin() as session:
        ballot = await session.get(Ballot, job.proposal_id)
        ballot.displayed_version = -1  # Existing installations can retain a dirty marker.
    async with sessions() as session:
        assert (await session.scalars(refreshable_posts(1))).all() == []
    from types import SimpleNamespace

    bot = SimpleNamespace(
        databases=SimpleNamespace(primary_sessions=sessions), fetch_channel=AsyncMock()
    )
    await VotingController(bot).render(job.proposal_id)
    bot.fetch_channel.assert_not_awaited()


async def test_archived_department_does_not_exclude_live_main_boa_post(sessions):
    job = await closed(sessions)
    await process_transition(sessions, job.id, **actions())
    async with sessions() as session:
        assert (await session.scalars(refreshable_posts(1))).all() == [job.proposal_id]
        ballot = await session.get(Ballot, job.proposal_id)
        assert ballot.displayed_version < ballot.version


@pytest.mark.parametrize(
    "area,type_key", [("class_x", "motion"), ("security", "secret"), ("main_boa", "private")]
)
async def test_restricted_or_final_stages_do_not_forward(sessions, area, type_key):
    job = await closed(sessions, area=area, proposal_type=type_key)
    assert job.next_state == "skipped" and job.next_channel_id is None


async def test_storage_failure_never_forwards_or_deletes_or_blindly_retries(sessions):
    job = await closed(sessions)
    calls = actions()
    calls["send_storage"].side_effect = TimeoutError("unknown delivery")
    result = await process_transition(sessions, job.id, **calls)
    assert result.storage_state == "uncertain" and not result.deleted
    await process_transition(sessions, job.id, **calls)
    calls["send_storage"].assert_awaited_once()
    calls["send_next"].assert_not_awaited()
    calls["delete_original"].assert_not_awaited()


async def test_forward_failure_preserves_storage_and_original(sessions):
    job = await closed(sessions)
    calls = actions()
    calls["send_next"].side_effect = TimeoutError("unknown delivery")
    result = await process_transition(sessions, job.id, **calls)
    assert result.storage_state == "posted" and result.next_state == "uncertain"
    calls["delete_original"].assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(Proposal, job.proposal_id)).status == "passed"


async def test_delete_retry_never_reposts_confirmed_destinations(sessions):
    job = await closed(sessions)
    calls = actions()
    calls["delete_original"].side_effect = [RuntimeError("blocked deletion"), None]
    with pytest.raises(RuntimeError):
        await process_transition(sessions, job.id, **calls)
    assert not (await get_job(sessions, job.id)).deleted
    result = await process_transition(sessions, job.id, **calls)
    assert result.deleted
    calls["send_storage"].assert_awaited_once()
    calls["send_next"].assert_awaited_once()


async def test_replay_and_restart_preserve_receipts(sessions):
    job = await closed(sessions)
    calls = actions()
    await process_transition(sessions, job.id, **calls)
    await process_transition(sessions, job.id, **calls)
    calls["delete_original"].assert_awaited_once()
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Transition)) == 1


async def test_preflight_failure_sends_nothing(sessions):
    job = await closed(sessions)
    calls = actions()
    calls["preflight"].side_effect = ValueError("wrong server or permissions")
    with pytest.raises(ValueError):
        await process_transition(sessions, job.id, **calls)
    assert (await get_job(sessions, job.id)).storage_state == "pending"
    calls["send_storage"].assert_not_awaited()
    calls["delete_original"].assert_not_awaited()


async def test_veto_routes_to_failed_storage_without_main_stage(sessions):
    job = await closed(sessions, result="vetoed")
    config = load_areas("config/areas.json")
    group = config["areas"]["security"]["channel_group"]
    assert job.storage_channel_id == config["channel_groups"][group]["failed"]
    assert job.snapshot["status"] == "vetoed" and job.next_channel_id is None
    calls = actions()
    result = await process_transition(sessions, job.id, **calls)
    calls["send_next"].assert_not_awaited()
    assert result.deleted and result.storage_state == "posted"
    async with sessions() as session:
        assert (await session.get(Proposal, job.proposal_id)).status == "vetoed"
