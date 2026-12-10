import uuid
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import PrimaryBase, PromotionApplication
from tanos.promotion_rules import load_promotions, validate_application
from tanos.promotions import PromotionController, decide, store_application
from tanos.roblox_groups import RobloxGroups


@pytest.fixture
async def setup():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    controller = PromotionController(S(databases=S(primary_sessions=sessions), add_view=Mock()))
    config = controller.config
    snapshot = dict(
        config,
        **config["applications"]["Priority D"],
        application="Priority D",
        answers=["answer"] * len(config["applications"]["Priority D"]["questions"]),
    )
    snapshot.pop("applications")
    yield controller, sessions, snapshot
    await engine.dispose()


@pytest.mark.parametrize(
    "name,starting,target", [("Priority D", 1, 3), ("Priority C", 3, 4), ("Priority B", 4, 5)]
)
def test_exact_promotion_rules_and_questions(name, starting, target):
    config = load_promotions()
    answers = ["answer"] * len(config["applications"][name]["questions"])
    assert validate_application(config, name, starting, answers) == answers
    assert config["applications"][name]["target_rank"] == target
    with pytest.raises(PermissionError):
        validate_application(config, name, target, answers)


async def test_single_active_application_and_idempotency(setup):
    _, sessions, snapshot = setup
    identity = uuid.uuid4()
    await store_application(sessions, identity, 1, snapshot)
    assert await store_application(sessions, identity, 1, snapshot) == identity
    with pytest.raises(ValueError, match="already"):
        await store_application(sessions, uuid.uuid4(), 1, snapshot)
    with pytest.raises(PermissionError):
        await store_application(sessions, identity, 2, snapshot)


async def review(sessions, snapshot):
    identity = uuid.uuid4()
    await store_application(sessions, identity, 1, snapshot)
    async with sessions.begin() as session:
        item = await session.get(PromotionApplication, identity)
        item.state, item.receipts = "review", {"review": {"state": "posted", "id": 123}}
    return identity


async def test_decision_binding_and_final_decision(setup):
    _, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    with pytest.raises(PermissionError):
        await decide(
            sessions,
            identity,
            2,
            snapshot["discord_guild_id"],
            snapshot["review_channel_id"],
            999,
            "feedback",
            True,
        )
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "feedback",
        True,
    )
    with pytest.raises(ValueError):
        await decide(
            sessions,
            identity,
            3,
            snapshot["discord_guild_id"],
            snapshot["review_channel_id"],
            123,
            "changed",
            False,
        )


async def test_rank_confirmation_precedes_passed_storage(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "Accepted",
        True,
    )
    controller.groups = S(promote=AsyncMock(side_effect=RuntimeError("unconfirmed")))
    controller.send = AsyncMock()
    with pytest.raises(RuntimeError):
        await controller.process(identity)
    controller.send.assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "ranking"
    controller.groups.promote.side_effect = None
    await controller.process(identity)
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "passed"


async def test_denial_never_ranks_and_archive_before_delete(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "Denied",
        False,
    )
    controller.groups = S(promote=AsyncMock())
    controller.send = AsyncMock(return_value=True)
    original = S(delete=AsyncMock())
    controller.channel = AsyncMock(return_value=S(get_partial_message=Mock(return_value=original)))
    await controller.process(identity)
    controller.groups.promote.assert_not_awaited()
    assert [call.args[1] for call in controller.send.call_args_list] == ["storage", "feedback"]
    original.delete.assert_awaited_once()
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "done"


async def test_discord_send_uncertainty_does_not_duplicate(setup):
    controller, sessions, snapshot = setup
    identity = uuid.uuid4()
    await store_application(sessions, identity, 1, snapshot)
    channel = S(send=AsyncMock(side_effect=RuntimeError("unknown send")))
    controller.channel = AsyncMock(return_value=channel)
    with pytest.raises(RuntimeError):
        await controller.send(identity, "review", "review_channel_id")
    assert not await controller.send(identity, "review", "review_channel_id")
    channel.send.assert_awaited_once()


async def test_cloud_role_resume_preserves_other_roles():
    groups = RobloxGroups(None, 32586058, "fake-key")
    source, target, other = (
        "groups/32586058/roles/11",
        "groups/32586058/roles/33",
        "groups/32586058/roles/22",
    )
    groups.membership = AsyncMock(
        return_value=(
            {"path": "groups/32586058/memberships/1", "roles": [source, target, other]},
            {source: 1, target: 3, other: 2},
            3,
        )
    )
    groups.request, groups.rank = AsyncMock(), AsyncMock(return_value=3)
    await groups.promote(1, 1, 3)
    assert groups.request.call_args_list[0].kwargs["json"] == {"role": target}
    assert groups.request.call_args_list[1].kwargs["json"] == {"role": source}
    assert groups.request.await_count == 2


async def test_rank_change_never_demotes():
    groups = RobloxGroups(None, 32586058, "fake-key")
    groups.membership = AsyncMock(return_value=({}, {}, 5))
    groups.request = AsyncMock()
    with pytest.raises(PermissionError):
        await groups.promote(1, 1, 3)
    groups.request.assert_not_awaited()


async def test_current_review_channel_access_is_required(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    access = S(view_channel=True)
    member = S(id=2)
    channel = S(
        guild=S(fetch_member=AsyncMock(return_value=member)),
        permissions_for=Mock(return_value=access),
    )
    controller.channel = AsyncMock(return_value=channel)
    interaction = S(
        user=S(id=2, bot=False),
        guild_id=snapshot["discord_guild_id"],
        channel_id=snapshot["review_channel_id"],
        message=S(id=123),
    )
    await controller.authorize(interaction, identity, interaction)
    channel.guild.fetch_member.assert_awaited_once_with(2)
    access.view_channel = False
    with pytest.raises(PermissionError):
        await controller.authorize(interaction, identity, interaction)


async def test_archive_failure_keeps_review_original(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "Denied",
        False,
    )
    controller.send = AsyncMock(return_value=False)
    controller.channel = AsyncMock()
    await controller.process(identity)
    controller.channel.assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "failed"


def test_application_embed_keeps_long_answers_within_discord_limit():
    config = load_promotions()
    application = config["applications"]["Priority C"]
    item = S(
        id=uuid.uuid4(),
        user_id=1,
        state="passed",
        reviewer_id=2,
        feedback="f" * 1000,
        snapshot=dict(
            application,
            application="Priority C",
            answers=["_" * 500] * len(application["questions"]),
        ),
    )
    controller = PromotionController(S(databases=S(primary_sessions=None)))
    embed = controller.embed(item)
    assert len(embed) < 6000
    assert all(len(field.value) <= 1024 for field in embed.fields)


async def test_changed_bloxlink_account_blocks_ranking(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, dict(snapshot, discord_user_id=9))
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "Approved",
        True,
    )
    controller.bloxlink = S(lookup=AsyncMock(return_value=999))
    controller.groups = S(promote=AsyncMock())
    await controller.process(identity)
    controller.groups.promote.assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "rank_conflict"


@pytest.mark.parametrize(
    "status,data,error",
    [
        (200, {"robloxID": "123"}, None),
        (404, {}, PermissionError),
        (200, {}, PermissionError),
        (401, {}, RuntimeError),
    ],
)
async def test_bloxlink_guild_lookup(status, data, error):
    from unittest.mock import MagicMock

    from tanos.bloxlink import Bloxlink

    response = S(status=status, json=AsyncMock(return_value=data))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=None)
    http = S(get=Mock(return_value=context))
    lookup = Bloxlink(http, 1084917060125069412, "fake-key")
    if error:
        with pytest.raises(error):
            await lookup.lookup(9)
    else:
        assert await lookup.lookup(9) == 123
    assert http.get.call_args.args[0].endswith("/guilds/1084917060125069412/discord-to-roblox/9")
    assert http.get.call_args.kwargs["headers"] == {"Authorization": "fake-key"}


async def test_review_details_preserve_profile_and_same_account_history(setup):
    controller, sessions, snapshot = setup
    previous = await review(sessions, snapshot)
    await controller.set_state(previous, "done")
    identity = uuid.uuid4()
    await store_application(sessions, identity, 1, dict(snapshot, discord_user_id=9))
    controller.groups = S(
        profile=AsyncMock(
            return_value={
                "username": "Example",
                "display_name": "Example Display",
                "created": "2020-01-01",
                "status": "Active",
                "avatar_url": "https://example.com/avatar.png",
            }
        )
    )
    async with sessions() as session:
        item = await session.get(PromotionApplication, identity)
    await controller.collect_review_details(item)
    async with sessions() as session:
        saved = await session.get(PromotionApplication, identity)
    assert "spam_count" not in saved.snapshot
    embed = controller.embed(saved)
    assert embed.author.name == "Class D Application"
    assert embed.title == "Example's Application (Test subject)"
    assert not any("Monarch Corporation role:" in field.value for field in embed.fields)
    assert "<@9>" in next(
        field.value for field in embed.fields if field.name == "Roblox Account Details"
    )
    assert not embed.footer.text
    assert not any(
        field.name
        in {
            "Applicant",
            "Discord Applicant",
            "Possible recent duplicate",
            "Possible application spam",
        }
        for field in embed.fields
    )
    assert embed.thumbnail.url == "https://example.com/avatar.png"
    assert "2020-01-01" in next(
        field.value for field in embed.fields if field.name == "Roblox Account Details"
    )
    await controller.collect_review_details(saved)
    controller.groups.profile.assert_awaited_once()
    assert (
        await store_application(sessions, identity, 1, dict(snapshot, discord_user_id=9))
        == identity
    )


async def test_approve_without_modal_and_denial_requires_feedback(setup):
    from tanos.promotions import ApplicationView

    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    controller.authorize = AsyncMock()
    interaction = S(
        user=S(id=2),
        guild_id=snapshot["discord_guild_id"],
        channel_id=snapshot["review_channel_id"],
        message=S(id=123),
        response=S(defer=AsyncMock(), send_modal=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    view = ApplicationView(controller, identity)
    await view.children[0].callback(interaction)
    interaction.response.send_modal.assert_not_awaited()
    interaction.followup.send.assert_awaited_once_with("Confirmed", ephemeral=True)
    async with sessions() as session:
        item = await session.get(PromotionApplication, identity)
    assert item.state == "approved" and item.feedback == ""
    embed = controller.embed(item)
    assert any(field.name == "Reviewed by:" and "<@2>" == field.value for field in embed.fields)
    assert not any(field.name == "Reviewer Feedback" for field in embed.fields)
    with pytest.raises(ValueError, match="no longer"):
        await decide(
            sessions, identity, 2, interaction.guild_id, interaction.channel_id, 123, "", False
        )


async def test_manual_department_approval_never_changes_roblox_rank(setup):
    controller, sessions, snapshot = setup
    snapshot = dict(snapshot, auto_rank=False, roblox_group_id=999)
    identity = await review(sessions, snapshot)
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "",
        True,
    )
    controller.groups = S(promote=AsyncMock())
    await controller.process(identity)
    controller.groups.promote.assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "passed"


@pytest.mark.parametrize(
    "rank,memberships,expected",
    [
        (1, {33850667: 1}, {"Priority D", "The Directive"}),
        (1, {}, {"Priority D", "The Directive"}),
        (3, {33850667: 2}, {"Priority C", "Research Institute"}),
        (4, {33089530: 1}, {"Priority B", "Research Institute"}),
        (5, {32605966: 2}, {"Security Corps", "Monarch Human Services", "The Directive"}),
    ],
)
async def test_department_menu_uses_live_membership_and_cumulative_access(
    setup, rank, memberships, expected
):
    controller, _, _ = setup
    controller.groups = S(public_memberships=AsyncMock(return_value=memberships))
    if rank >= 3:
        expected = expected | {"Logistics and Engineering Services"}
    assert set(await controller.available_applications(1, rank)) == expected


async def test_department_form_routes_to_department_and_feedback_to_community(setup):
    from tanos.promotion_forms import ApplicationDraft, SubmitView

    controller, sessions, _ = setup
    controller.groups = S(
        rank=AsyncMock(return_value=3), public_memberships=AsyncMock(return_value={})
    )
    controller.bloxlink = S(lookup=AsyncMock(return_value=1))
    interaction = S(
        user=S(id=9),
        guild_id=controller.config["discord_guild_id"],
        channel_id=99,
        guild=S(fetch_member=AsyncMock()),
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    draft = ApplicationDraft(controller, interaction, "Security Corps")
    controller.drafts[9] = draft
    draft.roblox_id = 1
    draft.answers = ["answer"] * len(draft.application["questions"])
    await SubmitView(draft).children[0].callback(interaction)
    async with sessions() as session:
        from sqlalchemy import select

        item = await session.scalar(select(PromotionApplication))
    assert item.snapshot["discord_guild_id"] == 1120366293304999936
    assert item.snapshot["feedback_guild_id"] == 1084917060125069412
    assert item.snapshot["roblox_group_id"] == 33089530
    assert item.snapshot["auto_rank"] is False
    assert item.snapshot["passed_channel_id"] == 1559059646558240808


@pytest.mark.parametrize("rank", [1, 3, 4, 5, 100, 255])
async def test_directive_available_to_every_priority_without_group_membership(setup, rank):
    controller, _, _ = setup
    controller.groups = S(public_memberships=AsyncMock(return_value={}))
    assert "The Directive" in await controller.available_applications(1, rank)


@pytest.mark.parametrize("emoji,accepted", [("\u2705", True), ("\u274c", False)])
async def test_review_reaction_records_decision_and_processes_storage(setup, emoji, accepted):
    controller, sessions, snapshot = setup
    identity = await review(sessions, dict(snapshot, department=True))
    controller.bot.user = S(id=999)
    member = S(id=2, bot=False)
    controller.channel = AsyncMock(
        return_value=S(
            guild=S(fetch_member=AsyncMock(return_value=member)),
            permissions_for=Mock(return_value=S(view_channel=True)),
        )
    )
    controller.process = AsyncMock()
    payload = S(
        emoji=emoji,
        user_id=2,
        message_id=123,
        guild_id=snapshot["discord_guild_id"],
        channel_id=snapshot["review_channel_id"],
    )
    await controller.reaction(payload)
    async with sessions() as session:
        item = await session.get(PromotionApplication, identity)
    assert item.state == ("approved" if accepted else "failed")
    assert item.reviewer_id == 2 and item.feedback == ""
    assert controller.process.await_count == 2
    await controller.reaction(payload)
    assert controller.process.await_count == 2


async def test_review_reaction_rejects_bot_and_missing_channel_access(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, snapshot)
    controller.bot.user = S(id=999)
    member = S(id=2, bot=False)
    permissions = S(view_channel=False)
    controller.channel = AsyncMock(
        return_value=S(
            guild=S(fetch_member=AsyncMock(return_value=member)),
            permissions_for=Mock(return_value=permissions),
        )
    )
    payload = S(
        emoji="\u2705",
        user_id=2,
        message_id=123,
        guild_id=snapshot["discord_guild_id"],
        channel_id=snapshot["review_channel_id"],
    )
    await controller.reaction(payload)
    permissions.view_channel = True
    member.bot = True
    await controller.reaction(payload)
    async with sessions() as session:
        assert (await session.get(PromotionApplication, identity)).state == "review"


@pytest.mark.parametrize(
    "accepted,name,expected_feedback",
    [
        (True, "Security Corps", True),
        (False, "Security Corps", False),
        (False, "The Directive", True),
    ],
)
async def test_department_feedback_routing(setup, accepted, name, expected_feedback):
    controller, sessions, snapshot = setup
    snapshot = dict(snapshot, department=True, auto_rank=False, application=name, discord_user_id=9)
    identity = await review(sessions, snapshot)
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "Reason" if not accepted else "",
        accepted,
    )
    await controller.set_state(identity, "passed" if accepted else "failed")
    controller.send = AsyncMock(return_value=True)
    controller.channel = AsyncMock(
        return_value=S(get_partial_message=Mock(return_value=S(delete=AsyncMock())))
    )
    await controller.process(identity)
    steps = [call.args[1] for call in controller.send.call_args_list]
    assert steps == (["storage", "feedback"] if expected_feedback else ["storage"])


async def test_department_acceptance_is_plain_dm_not_feedback_channel(setup):
    controller, sessions, snapshot = setup
    identity = await review(
        sessions,
        dict(
            snapshot,
            department=True,
            auto_rank=False,
            application="Security Corps",
            discord_user_id=9,
        ),
    )
    await controller.set_state(identity, "passed")
    dm = S(send=AsyncMock(return_value=S(id=456)))
    controller.bot.fetch_user = AsyncMock(return_value=S(create_dm=AsyncMock(return_value=dm)))
    controller.channel = AsyncMock()
    await controller.send(identity, "feedback", "feedback_channel_id")
    controller.channel.assert_not_awaited()
    dm.send.assert_awaited_once()
    assert (
        dm.send.call_args.args[0]
        == "Your **Security Corps** application has been accepted. Please wait for a Security Corps High Rank to message you with further instructions."
    )


async def test_directive_denial_dm_has_no_reason(setup):
    controller, sessions, snapshot = setup
    identity = await review(
        sessions, dict(snapshot, department=True, application="The Directive", discord_user_id=9)
    )
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        "",
        False,
    )
    dm = S(send=AsyncMock(return_value=S(id=456)))
    controller.bot.fetch_user = AsyncMock(return_value=S(create_dm=AsyncMock(return_value=dm)))
    await controller.send(identity, "feedback", "feedback_channel_id")
    assert (
        dm.send.call_args.args[0]
        == "Your The Directive application has been denied. Please try again."
    )


@pytest.mark.parametrize(
    "accepted,feedback,expected",
    [
        (True, "", "<@9> Your **Class D** application has been **approved**."),
        (
            False,
            "Question 4 wrong. Check information.",
            "<@9> Your **Class D** application has been **denied**.\n**Reason:** Question 4 wrong. Check information.",
        ),
        (False, "", "<@9> Your **Class D** application has been **denied**."),
    ],
)
async def test_priority_feedback_is_plain_message(setup, accepted, feedback, expected):
    controller, sessions, snapshot = setup
    identity = await review(sessions, dict(snapshot, discord_user_id=9))
    await decide(
        sessions,
        identity,
        2,
        snapshot["discord_guild_id"],
        snapshot["review_channel_id"],
        123,
        feedback,
        accepted,
    )
    await controller.set_state(identity, "passed" if accepted else "failed")
    channel = S(send=AsyncMock(return_value=S(id=456)))
    controller.channel = AsyncMock(return_value=channel)
    await controller.send(identity, "feedback", "feedback_channel_id")
    assert channel.send.call_args.args[0] == expected
    assert "embed" not in channel.send.call_args.kwargs
    allowed = channel.send.call_args.kwargs["allowed_mentions"]
    assert allowed.users[0].id == 9 and not allowed.roles and not allowed.everyone


async def test_priority_x_reserves_decision_until_reason_submitted(setup):
    controller, sessions, snapshot = setup
    identity = await review(sessions, dict(snapshot, discord_user_id=9))
    controller.bot.user = S(id=999)
    member = S(id=2, bot=False)
    controller.channel = AsyncMock(
        return_value=S(
            guild=S(fetch_member=AsyncMock(return_value=member)),
            permissions_for=Mock(return_value=S(view_channel=True)),
        )
    )
    controller.send = AsyncMock(return_value=True)
    payload = S(
        emoji="\u274c",
        user_id=2,
        message_id=123,
        guild_id=snapshot["discord_guild_id"],
        channel_id=snapshot["review_channel_id"],
    )
    await controller.reaction(payload)
    async with sessions() as session:
        item = await session.get(PromotionApplication, identity)
    assert item.state == "denial_feedback" and item.reviewer_id == 2
    controller.send.assert_awaited_once_with(identity, "denial_prompt", "review_channel_id")
    with pytest.raises(PermissionError):
        await decide(
            sessions, identity, 3, payload.guild_id, payload.channel_id, 123, "reason", False
        )
    with pytest.raises(PermissionError):
        await decide(sessions, identity, 2, payload.guild_id, payload.channel_id, 123, "", False)
    await decide(
        sessions, identity, 2, payload.guild_id, payload.channel_id, 123, "Question 4 wrong.", False
    )
    async with sessions() as session:
        item = await session.get(PromotionApplication, identity)
    assert item.state == "failed" and item.feedback == "Question 4 wrong."


@pytest.mark.parametrize("directive_rank,eligible", [(1, True), (2, False)])
async def test_past_approval_does_not_hide_directive_after_rejoining(
    setup, directive_rank, eligible
):
    controller, sessions, snapshot = setup
    identity = await review(
        sessions, dict(snapshot, application="The Directive", department=True, accepted=True)
    )
    await controller.set_state(identity, "done")
    controller.groups = S(public_memberships=AsyncMock(return_value={33850667: directive_rank}))
    options = await controller.available_applications(1, 3)
    assert ("The Directive" in options) is eligible


async def test_directive_acceptance_dm_requests_role_update(setup):
    controller, sessions, snapshot = setup
    identity = await review(
        sessions, dict(snapshot, department=True, application="The Directive", discord_user_id=9)
    )
    await controller.set_state(identity, "passed")
    dm = S(send=AsyncMock(return_value=S(id=456)))
    controller.bot.fetch_user = AsyncMock(return_value=S(create_dm=AsyncMock(return_value=dm)))
    await controller.send(identity, "feedback", "feedback_channel_id")
    assert (
        dm.send.call_args.args[0]
        == "Your **The Directive** application has been accepted. Update your roles."
    )


async def test_priority_e_blocks_all_applications(setup):
    controller, _, _ = setup
    with pytest.raises(PermissionError, match="Class E"):
        await controller.available_applications(1, 2)


async def test_blacklist_persists_and_blocks_discord_and_roblox_accounts(setup, tmp_path):
    controller, _, _ = setup
    controller.blacklist_path = tmp_path / "blacklist.json"
    controller.bloxlink = S(lookup=AsyncMock(return_value=123))
    source = S(
        guild_id=controller.config["discord_guild_id"],
        user=S(id=55),
        guild=S(
            fetch_member=AsyncMock(return_value=S(id=55, guild_permissions=S(administrator=True)))
        ),
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await controller.blacklist_command(source, "add", S(id=9))
    with pytest.raises(PermissionError, match="blacklisted"):
        controller.check_blacklist(discord_id=9)
    with pytest.raises(PermissionError, match="blacklisted"):
        controller.check_blacklist(roblox_id=123)
    assert controller.blacklist_path.exists()
    source.guild.fetch_member.return_value.guild_permissions.administrator = False
    await controller.blacklist_command(source, "remove", S(id=9))
    assert "9" in controller.blacklist()
    source.guild.fetch_member.return_value.guild_permissions.administrator = True
    await controller.blacklist_command(source, "remove", S(id=9))
    controller.check_blacklist(discord_id=9, roblox_id=123)
