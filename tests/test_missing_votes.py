import asyncio
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.config import AREA_ROLES
from tanos.missing_votes import (
    find_current_proposal,
    missing_voter_ids,
    proposal_selector,
    report_messages,
    show_missing_votes,
)
from tanos.models import PrimaryBase, Proposal, ProposalPost, Vote
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def seed(sessions, area="main_boa"):
    async with sessions.begin() as session:
        proposal = Proposal(
            guild_id=1,
            area=area,
            author_id=9,
            title="Private title",
            body="Body",
            status="submitted",
            motion_number=1,
            proposal_type="motion",
        )
        session.add(proposal)
        await session.flush()
        receipt = ProposalPost(
            proposal_id=proposal.id, request_id=10, channel_id=20, message_id=30, state="posted"
        )
        session.add(receipt)
    return proposal.id


async def test_stage_fresh_roles_and_abstentions_determine_missing(sessions):
    pid = await seed(sessions)
    async with sessions.begin() as session:
        session.add_all(
            [
                Vote(proposal_id=pid, voter_id=2, stage="initial", choice="yes"),
                Vote(proposal_id=pid, voter_id=3, stage="main_boa", choice="no"),
                Vote(proposal_id=pid, voter_id=4, stage="main_boa", choice="abstain"),
                Vote(proposal_id=pid, voter_id=99, stage="main_boa", choice="yes"),
            ]
        )
    roster = {2: {REPRESENTATIVE}, 3: {ADMINISTRATOR}, 4: {OVERWATCH, REPRESENTATIVE}, 5: {999}}
    async with sessions() as session:
        proposal = await session.get(Proposal, pid)
        required, voted, missing = await missing_voter_ids(session, proposal, roster)
        assert required == {2, 3, 4}
        assert voted == {3}
        assert missing == {2, 4}
        assert await session.scalar(select(func.count()).select_from(Vote)) == 4
        assert proposal.status == "submitted"


async def test_reference_lookup_is_guild_and_current_message_scoped(sessions):
    pid = await seed(sessions)
    async with sessions() as session:
        for reference in [
            "MOTION-0001",
            "motion-1",
            str(pid),
            "https://discord.com/channels/1/20/30",
        ]:
            proposal, receipt = await find_current_proposal(session, reference, 1)
            assert proposal.id == pid and receipt.message_id == 30
        with pytest.raises(ValueError):
            await find_current_proposal(session, "MOTION-0001", 2)
        with pytest.raises(ValueError):
            await find_current_proposal(session, "https://discord.com/channels/1/20/31", 1)
    with pytest.raises(ValueError):
        proposal_selector("https://discord.com/channels/2/20/30", 1)
    with pytest.raises(ValueError):
        proposal_selector("not a proposal", 1)


async def test_hidden_channel_cannot_expose_missing_voters(sessions):
    await seed(sessions)
    member = S(id=9, roles=[S(id=ADMINISTRATOR)])
    bot = S(
        settings=S(guild_id=1),
        databases=S(primary_sessions=sessions),
        voting=S(
            lock=asyncio.Lock(),
            roster=AsyncMock(return_value=({9: {ADMINISTRATOR}, 10: {REPRESENTATIVE}}, 0)),
            membership_revision=0,
        ),
        fetch_channel=AsyncMock(
            return_value=S(
                guild=S(id=1),
                permissions_for=lambda _: S(view_channel=False, read_message_history=False),
            )
        ),
    )
    source = S(
        guild_id=1,
        user=S(id=9, bot=False),
        guild=S(fetch_member=AsyncMock(return_value=member)),
        response=S(send_message=AsyncMock(), defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await show_missing_votes(bot, source, "MOTION-0001")
    text = source.followup.send.call_args.args[0]
    assert "do not permit" in text
    assert "<@10>" not in text and "Private title" not in text
    bot.fetch_channel.return_value.permissions_for = lambda _: S(
        view_channel=True, read_message_history=True
    )
    await show_missing_votes(bot, source, "MOTION-0001")
    call = source.followup.send.call_args
    assert "<@10>" in call.args[0]
    assert call.kwargs["ephemeral"] is True
    assert call.kwargs["allowed_mentions"].users is False
    assert "<@9>" in call.args[0]


def test_report_chunks_closed_ballots_and_empty_electorate():
    proposal = S(
        guild_id=1, area="class_x", status="submitted", proposal_type="motion", motion_number=1
    )
    receipt = S(channel_id=20, message_id=30)
    missing = set(range(100000000000000000, 100000000000000500))
    pages = report_messages(proposal, receipt, missing, set(), missing)
    assert len(pages) > 1 and all(len(page) <= 2000 for page in pages)
    text = "\n".join(pages)
    assert all(text.count(f"<@{uid}>") == 1 for uid in missing)
    assert "No eligible voters" in report_messages(proposal, receipt, set(), set(), set())[0]
    proposal.status = "vetoed"
    assert "Voting is closed" in report_messages(proposal, receipt, missing, set(), missing)[0]
    assert "<@" not in report_messages(proposal, receipt, missing, set(), missing)[0]


async def test_department_report_uses_department_roles(sessions):
    pid = await seed(sessions, area="security")
    roster = {2: {AREA_ROLES["security"]}, 3: {OVERWATCH}, 4: {ADMINISTRATOR}}
    async with sessions() as session:
        proposal = await session.get(Proposal, pid)
        required, _, missing = await missing_voter_ids(session, proposal, roster)
        assert required == missing == {2}


async def test_missing_votes_command_is_registered_with_required_reference():
    from tanos.bot import TanOSBot
    from tanos.config import Settings

    settings = Settings(
        token="test-token",
        guild_id=1,
        primary_url="sqlite+aiosqlite:///:memory:",
        ledger_url="sqlite+aiosqlite:///:memory:",
    )
    bot = TanOSBot(settings)
    try:
        command = bot.tree.get_command("missing-votes")
        assert command is not None and command.guild_only
        assert len(command.parameters) == 1
        assert command.parameters[0].name == "proposal" and command.parameters[0].required
    finally:
        await bot.close()
