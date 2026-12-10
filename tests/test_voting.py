import uuid
from types import SimpleNamespace as S

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.config import AREA_ROLES
from tanos.models import AuditEvent, Ballot, PrimaryBase, Proposal, ProposalPost, Vote
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE
from tanos.voting import StaleRosterError, apply_ballot, required_voters
from tanos.voting_ui import VotingController, VotingView


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def proposal(sessions, area="security"):
    async with sessions.begin() as session:
        item = Proposal(
            guild_id=1, area=area, author_id=9, title="Title", body="Body", status="submitted"
        )
        session.add(item)
        await session.flush()
        session.add(
            ProposalPost(
                proposal_id=item.id, request_id=10, channel_id=20, message_id=30, state="posted"
            )
        )
    return item.id


def roster(*ids):
    return {user_id: {AREA_ROLES["security"]} for user_id in ids}


async def cast(sessions, item, members, actor=2, choice="yes", **overrides):
    values = {"actor_id": actor, "choice": choice, "channel_id": 20, "message_id": 30}
    values.update(overrides)
    return await apply_ballot(sessions, item, 1, members, **values)


async def test_every_department_member_required_and_majority(sessions):
    item = await proposal(sessions)
    first = await cast(sessions, item, roster(2, 3, 4))
    assert first.required_ids == [2, 3, 4] and first.closed_at is None
    await cast(sessions, item, roster(2, 3, 4), actor=3)
    final = await cast(sessions, item, roster(2, 3, 4), actor=4, choice="no")
    assert final.closed_at and final.approve_count == 2 and final.reject_count == 1
    async with sessions() as session:
        assert (await session.get(Proposal, item)).status == "passed"


async def test_tie_fails_and_closed_vote_is_rejected(sessions):
    item = await proposal(sessions)
    await cast(sessions, item, roster(2, 3))
    await cast(sessions, item, roster(2, 3), actor=3, choice="no")
    async with sessions() as session:
        assert (await session.get(Proposal, item)).status == "failed"
    with pytest.raises(ValueError, match="closed"):
        await cast(sessions, item, roster(2, 3))


async def test_vote_change_and_replay_keep_one_vote(sessions):
    item = await proposal(sessions)
    await cast(sessions, item, roster(2, 3))
    await cast(sessions, item, roster(2, 3))
    ballot = await cast(sessions, item, roster(2, 3), choice="no")
    assert ballot.approve_count == 0 and ballot.reject_count == 1
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 1


async def test_new_role_holder_becomes_required(sessions):
    item = await proposal(sessions)
    await cast(sessions, item, roster(2, 3))
    ballot = await cast(sessions, item, roster(2, 3, 4), actor=3)
    assert ballot.closed_at is None and ballot.required_ids == [2, 3, 4]


async def test_lost_role_vote_does_not_count_and_departure_can_close(sessions):
    item = await proposal(sessions)
    await cast(sessions, item, roster(2, 3, 4), actor=3, choice="no")
    await cast(sessions, item, roster(2, 3, 4))
    ballot = await apply_ballot(sessions, item, 1, roster(2), actor_id=99)
    assert ballot.approve_count == 1 and ballot.reject_count == 0 and ballot.closed_at
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 2


async def test_empty_electorate_does_not_close(sessions):
    item = await proposal(sessions)
    ballot = await apply_ballot(sessions, item, 1, {}, actor_id=99)
    assert not ballot.closed_at


async def test_temporary_single_approval_passes_without_all_voters(sessions):
    item = await proposal(sessions)
    ballot = await cast(sessions, item, roster(2, 3, 4), test_single_approval=True)
    assert ballot.closed_at and ballot.approve_count == 1
    async with sessions() as session:
        assert (await session.get(Proposal, item)).status == "passed"


async def test_temporary_mode_reject_does_not_close_early(sessions):
    item = await proposal(sessions)
    ballot = await cast(sessions, item, roster(2, 3), choice="no", test_single_approval=True)
    assert ballot.closed_at is None


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"members": {2: {ADMINISTRATOR}}}, PermissionError),
        ({"message_id": 999}, PermissionError),
        ({"choice": "abstain"}, ValueError),
    ],
)
async def test_unauthorized_or_invalid_vote_has_no_write(sessions, changes, error):
    item = await proposal(sessions)
    members = changes.pop("members", roster(2, 3))
    with pytest.raises(error):
        await cast(sessions, item, members, **changes)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0


async def test_audit_failure_rolls_back_vote(sessions):
    item = await proposal(sessions)

    def fail(*args):
        raise RuntimeError("injected audit failure")

    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError):
            await cast(sessions, item, roster(2))
    finally:
        event.remove(AuditEvent, "before_insert", fail)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0
        assert (await session.get(Proposal, item)).status == "submitted"


async def test_stale_roster_rolls_back_vote_and_closure(sessions):
    item = await proposal(sessions)
    answers = iter([True, False])
    with pytest.raises(StaleRosterError):
        await cast(sessions, item, roster(2), roster_current=lambda: next(answers))
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0
        assert await session.scalar(select(func.count()).select_from(Ballot)) == 0
        assert (await session.get(Proposal, item)).status == "submitted"


def test_main_boa_union_and_class_x_rosters():
    members = {
        2: {REPRESENTATIVE},
        3: {OVERWATCH},
        4: {REPRESENTATIVE, OVERWATCH},
        5: {ADMINISTRATOR},
    }
    assert required_voters("main_boa", members) == {2, 3, 4, 5}
    assert required_voters("class_x", members) == {3, 4, 5}


async def test_persistent_buttons_have_stable_ids_and_disable_at_closure():
    item = uuid.uuid4()
    first, restarted = VotingView(S(), item), VotingView(S(), item)
    assert first.is_persistent()
    assert [button.custom_id for button in first.children] == [
        button.custom_id for button in restarted.children
    ]
    assert all(button.disabled for button in VotingView(S(), item, closed=True).children)


async def test_incomplete_census_cannot_be_used():
    async def fetch_members(limit):
        assert limit is None
        yield S(id=2, bot=False, roles=[])

    guild = S(unavailable=False, member_count=2, fetch_members=fetch_members)
    bot = S(get_guild=lambda _: guild, settings=S(guild_id=1))
    with pytest.raises(StaleRosterError):
        await VotingController(bot).roster()


@pytest.mark.parametrize("role", [OVERWATCH, ADMINISTRATOR])
async def test_class_x_veto_closes_without_creating_vote(sessions, role):
    item = await proposal(sessions)
    members = roster(2, 3)
    members[9] = {role}
    ballot = await cast(sessions, item, members, actor=9, choice="veto")
    assert ballot.closed_at
    async with sessions() as session:
        assert (await session.get(Proposal, item)).status == "vetoed"
        assert await session.scalar(select(func.count()).select_from(Vote)) == 0
        assert await session.scalar(select(AuditEvent.action)) == "class_x_veto"


async def test_veto_requires_class_x_and_cannot_follow_pass(sessions):
    item = await proposal(sessions)
    with pytest.raises(PermissionError, match="Class-X"):
        await cast(sessions, item, roster(2), choice="veto")
    members = roster(2)
    members[9] = {OVERWATCH}
    await cast(sessions, item, members)
    with pytest.raises(ValueError, match="closed"):
        await cast(sessions, item, members, actor=9, choice="veto")


async def test_representative_ping_is_separate_and_deleted():
    from unittest.mock import AsyncMock

    from tanos.voter_ping import ping_representatives

    channel = S(send=AsyncMock())
    await ping_representatives(channel)
    call = channel.send.call_args
    assert call.args[0] == f"<@&{REPRESENTATIVE}>"
    assert call.kwargs["delete_after"] == 2
    mentions = call.kwargs["allowed_mentions"]
    assert [r.id for r in mentions.roles] == [REPRESENTATIVE]
    assert not mentions.everyone and not mentions.users


@pytest.mark.parametrize("role", [OVERWATCH, ADMINISTRATOR])
async def test_veto_reaction_prompts_once_in_class_x_discussion(sessions, role):
    from unittest.mock import AsyncMock

    from tanos.config import load_areas
    from tanos.veto_reaction import VETO_EMOJI_ID, handle_veto_reaction

    item = await proposal(sessions)
    async with sessions.begin() as session:
        (await session.get(Proposal, item)).motion_number = 1
    member = S(id=9, bot=False, roles=[S(id=role)])
    guild = S(fetch_member=AsyncMock(return_value=member))
    discussion = S(guild=S(id=1), send=AsyncMock())
    bot = S(
        settings=S(guild_id=1),
        user=S(id=100),
        get_guild=lambda _: guild,
        fetch_channel=AsyncMock(return_value=discussion),
        databases=S(primary_sessions=sessions),
        areas=load_areas("config/areas.json"),
    )

    async def veto_cast(proposal_id, context, choice):
        return await cast(sessions, proposal_id, {9: {role}}, actor=9, choice=choice)

    bot.voting = S(cast=AsyncMock(side_effect=veto_cast))
    payload = S(guild_id=1, channel_id=20, message_id=30, user_id=9, emoji=S(id=VETO_EMOJI_ID))
    await handle_veto_reaction(bot, payload)
    await handle_veto_reaction(bot, payload)
    bot.voting.cast.assert_awaited_once()
    discussion.send.assert_awaited_once()
    assert (
        discussion.send.call_args.args[0]
        == "<@9> You have vetoed proposal: MOTION-0001, please explain why."
    )
    assert (
        bot.fetch_channel.call_args.args[0] == bot.areas["channel_groups"]["group_8"]["discussion"]
    )
    assert [user.id for user in discussion.send.call_args.kwargs["allowed_mentions"].users] == [9]


async def test_non_class_x_reaction_cannot_veto(sessions):
    from unittest.mock import AsyncMock

    from tanos.veto_reaction import VETO_EMOJI_ID, handle_veto_reaction

    member = S(id=9, bot=False, roles=[S(id=REPRESENTATIVE)])
    bot = S(
        settings=S(guild_id=1),
        user=S(id=100),
        get_guild=lambda _: S(fetch_member=AsyncMock(return_value=member)),
        voting=S(cast=AsyncMock()),
    )
    await handle_veto_reaction(bot, S(guild_id=1, user_id=9, emoji=S(id=VETO_EMOJI_ID)))
    bot.voting.cast.assert_not_awaited()
