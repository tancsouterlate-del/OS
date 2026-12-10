import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.appeals import AppealStore
from tanos.models import PrimaryBase


@pytest.fixture
async def store():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield AppealStore(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


async def test_duplicate_pending_and_separate_types(store):
    first = await store.submit(1, "game", {"reason": "Appeal"}, 100)
    with pytest.raises(ValueError, match="already have"):
        await store.submit(1, "game", {}, 100)
    second = await store.submit(1, "discord", {}, 100)
    assert first.id != second.id
    assert len(await store.pending()) == 2


async def test_decision_persists_and_first_reviewer_wins(store):
    item = await store.submit(1, "game", {}, 100)
    result = await store.decide(item.id, 2, True, " Approved after review ")
    assert result.state == "approved"
    assert result.reviewer_id == 2
    assert result.decision_reason is None
    assert result.open_key is None
    with pytest.raises(ValueError, match="already been reviewed"):
        await store.decide(item.id, 3, False, "No")
    assert (await store.get(item.id)).state == "approved"
    assert await store.pending() == []
    await store.submit(1, "game", {}, 100)


async def test_self_review_and_empty_reason_fail_closed(store):
    item = await store.submit(1, "discord", {}, 100)
    with pytest.raises(ValueError, match="own appeal"):
        await store.decide(item.id, 1, True, "Yes")
    with pytest.raises(ValueError, match="decision reason"):
        await store.decide(item.id, 2, False, " ")
    assert (await store.get(item.id)).state == "pending"


async def test_unknown_appeal_type_rejected(store):
    with pytest.raises(ValueError, match="game or Discord"):
        await store.submit(1, "other", {}, 100)


async def test_ticket_numbers_are_durable_and_separate_per_kind(store):
    game = await store.submit(1, "game", {}, 100)
    other = await store.submit(2, "game", {}, 100)
    discord_case = await store.submit(1, "discord", {}, 200)
    assert await store.reserve_ticket(game.id) == 1
    assert await store.reserve_ticket(game.id) == 1
    assert await store.reserve_ticket(other.id) == 2
    assert await store.reserve_ticket(discord_case.id) == 1
    await store.patch(game.id, receipts={"ticket_channel_id": 999})
    assert (await store.get(game.id)).receipts == {"ticket_number": 1, "ticket_channel_id": 999}


async def test_review_access_rechecked_and_original_message_required(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, review_message_id=500)
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.config = {"enabled": True, "guild_id": 10}
    staff = S(id=2, bot=False)
    source = S(
        guild_id=10,
        user=staff,
        guild=S(fetch_member=AsyncMock(return_value=staff)),
        channel_id=100,
        message=S(id=500),
    )
    channel = S(id=100, permissions_for=lambda _: S(view_channel=False))
    controller.channel = AsyncMock(return_value=channel)
    with pytest.raises(ValueError, match="access"):
        await controller.authorize(source, row.id)
    channel.permissions_for = lambda _: S(view_channel=True)
    assert (await controller.authorize(source, row.id)).id == row.id
    source.message.id = 501
    with pytest.raises(ValueError, match="original"):
        await controller.authorize(source, row.id)
    source.user.id = 1
    with pytest.raises(ValueError, match="own appeal"):
        await controller.authorize(source, row.id)


async def test_storage_failure_keeps_active_review_and_decision_for_retry(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, review_message_id=500)
    await store.decide(row.id, 2, True, "Approved")
    review = S(fetch_message=AsyncMock())
    storage = S(send=AsyncMock(side_effect=RuntimeError("network")))
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(side_effect=[review, storage])
    controller.existing_message = AsyncMock(return_value=None)
    with pytest.raises(RuntimeError):
        await controller.reconcile(row.id)
    review.fetch_message.assert_not_awaited()
    result = await store.get(row.id)
    assert result.state == "approved" and not result.delivered


async def test_storage_receipt_and_dm_failure_still_complete_without_duplicate_storage(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    import discord

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "discord", {}, 100)
    await store.patch(row.id, review_message_id=500, receipts={"stored_message_id": 600})
    await store.decide(row.id, 2, False, "Denied")
    message = S(delete=AsyncMock())
    review = S(fetch_message=AsyncMock(return_value=message))
    storage = S(send=AsyncMock())
    denied = discord.Forbidden(S(status=403, reason="Forbidden"), "DM closed")
    controller = Appeals(
        S(databases=S(primary_sessions=store.sessions), fetch_user=AsyncMock(side_effect=denied))
    )
    controller.channel = AsyncMock(side_effect=[review, storage])
    await controller.reconcile(row.id)
    storage.send.assert_not_awaited()
    message.delete.assert_awaited_once()
    result = await store.get(row.id)
    assert result.delivered and result.receipts["notification"] == "unavailable"


async def test_ticket_reuses_channel_found_after_restart(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, receipts={"ticket_state": "creating", "ticket_number": 1})
    ticket = S(id=999, topic=f"TanOS appeal {row.id}")
    guild = S(
        fetch_member=AsyncMock(return_value=S(id=2, bot=False)),
        fetch_channels=AsyncMock(return_value=[ticket]),
        create_text_channel=AsyncMock(),
    )
    review = S(guild=guild, permissions_for=lambda _: S(view_channel=True))
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(return_value=review)
    assert (await controller.ticket(row.id, 2)).id == 999
    guild.create_text_channel.assert_not_awaited()
    assert (await store.get(row.id)).receipts["ticket_state"] == "created"


async def test_ticket_uncertain_creation_never_blindly_repeats(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, receipts={"ticket_state": "creating"})
    guild = S(
        fetch_member=AsyncMock(return_value=S(id=2, bot=False)),
        fetch_channels=AsyncMock(return_value=[]),
        create_text_channel=AsyncMock(),
    )
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.channel = AsyncMock(
        return_value=S(guild=guild, permissions_for=lambda _: S(view_channel=True))
    )
    with pytest.raises(ValueError, match="awaiting verification"):
        await controller.ticket(row.id, 2)
    guild.create_text_channel.assert_not_awaited()


async def test_review_buttons_survive_restart_and_forms_fit_discord(store):
    from types import SimpleNamespace as S

    from tanos.appeals_ui import AppealForm, Appeals, ReviewView, appeal_embed

    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    row = await store.submit(1, "game", {"appeal": "a" * 1000, "ban_reason": "b" * 800}, 100)
    view = ReviewView(controller, row.id)
    assert view.is_persistent()
    assert [b.label for b in view.children] == ["Approve", "Deny", "Open Ticket"]
    assert all(len(b.custom_id) <= 100 for b in view.children)
    form = AppealForm(controller, "game", 1)
    assert len(form.children) == 5
    assert all(len(f.label) <= 45 for f in form.children)
    assert len(appeal_embed(row)) < 6000


def test_appeal_schema_migration_primary_only_and_roundtrip(monkeypatch):
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    spec = importlib.util.spec_from_file_location(
        "appeal_migration", Path("migrations/versions/0016_ban_appeals.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        monkeypatch.setattr(module.context, "get_x_argument", lambda **_: {"database": "ledger"})
        module.upgrade()
        assert sa.inspect(conn).get_table_names() == []
        monkeypatch.setattr(module.context, "get_x_argument", lambda **_: {"database": "primary"})
        module.upgrade()
        assert set(sa.inspect(conn).get_table_names()) == {"ban_appeals", "appeal_counters"}
        module.downgrade()
        assert sa.inspect(conn).get_table_names() == []
    engine.dispose()


async def test_new_ticket_is_private_numbered_and_in_requested_category(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock, Mock

    import discord

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    await store.patch(row.id, review_message_id=500)
    staff, applicant, botmember, default, staffrole = [Mock() for _ in range(5)]
    staff.id, staff.bot = 2, False
    applicant.id = 1
    botmember.id = 9
    ticket = S(id=999, send=AsyncMock(return_value=S(id=777)))
    category = Mock(spec=discord.CategoryChannel)
    guild = S(
        default_role=default,
        fetch_member=AsyncMock(side_effect=[staff, applicant, botmember]),
        fetch_channels=AsyncMock(return_value=[]),
        create_text_channel=AsyncMock(return_value=ticket),
    )
    message = S(edit=AsyncMock())
    review = S(
        guild=guild,
        overwrites={
            default: discord.PermissionOverwrite(view_channel=False),
            staffrole: discord.PermissionOverwrite(view_channel=True),
        },
        permissions_for=lambda _: S(view_channel=True),
        fetch_message=AsyncMock(return_value=message),
    )
    controller = Appeals(S(databases=S(primary_sessions=store.sessions), user=S(id=9)))
    controller.channel = AsyncMock(side_effect=[review, category])
    result = await controller.ticket(row.id, 2)
    assert result.id == 999
    args = guild.create_text_channel.call_args
    assert args.args[0] == "active-game-ban-ticket-0001"
    assert args.kwargs["category"] is category
    assert args.kwargs["overwrites"][default].view_channel is False
    assert args.kwargs["overwrites"][applicant].send_messages is True
    assert args.kwargs["overwrites"][staffrole].view_channel is True
    assert (await store.get(row.id)).receipts["ticket_channel_id"] == 999


async def test_appeal_command_sends_exact_dm_prompt_and_choices(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from discord import app_commands

    from tanos.appeals_ui import Appeals

    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    member = S(id=1, bot=False, send=AsyncMock())
    interaction = S(
        guild_id=controller.config["guild_id"],
        guild=S(fetch_member=AsyncMock(return_value=member)),
        user=member,
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await controller.appeal(interaction)
    call = member.send.call_args
    assert call.args[0] == "What are you appealing?"
    assert [b.label for b in call.kwargs["view"].children] == ["Game Ban", "Discord Ban"]
    assert call.kwargs["view"].is_persistent()
    command = app_commands.Command(name="appeal", description="Appeal", callback=controller.appeal)
    assert command.parameters == []


async def test_closed_dms_produce_private_error_without_creating_case(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    import discord

    from tanos.appeals_ui import Appeals

    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    member = S(
        id=1,
        bot=False,
        send=AsyncMock(
            side_effect=discord.Forbidden(S(status=403, reason="Forbidden"), "Closed DMs")
        ),
    )
    interaction = S(
        guild_id=controller.config["guild_id"],
        guild=S(fetch_member=AsyncMock(return_value=member)),
        user=member,
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await controller.appeal(interaction)
    assert "Enable direct messages" in interaction.followup.send.call_args.args[0]
    assert interaction.followup.send.call_args.kwargs["ephemeral"] is True
    assert await store.pending() == []


async def test_dm_buttons_start_right_conversation_and_reject_server_clicks(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import AppealChoiceView, Appeals

    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.begin_conversation = AsyncMock()
    interaction = S(
        guild_id=None,
        user=S(id=1),
        response=S(defer=AsyncMock()),
        delete_original_response=AsyncMock(),
        edit_original_response=AsyncMock(),
    )
    view = AppealChoiceView(controller)
    await view.children[1].callback(interaction)
    controller.begin_conversation.assert_awaited_once_with(interaction, "discord")
    interaction.delete_original_response.assert_awaited_once()
    interaction.guild_id = 99
    controller.begin_conversation.reset_mock()
    await view.children[0].callback(interaction)
    controller.begin_conversation.assert_not_awaited()
    assert "DMs" in interaction.edit_original_response.call_args.kwargs["content"]


async def test_dm_form_rechecks_membership_then_submits_to_review(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock, Mock

    from tanos.appeals_ui import AppealForm, Appeals

    member = S(id=1, bot=False)
    guild = S(fetch_member=AsyncMock(return_value=member))
    controller = Appeals(
        S(databases=S(primary_sessions=store.sessions), get_guild=Mock(return_value=guild))
    )
    controller.reconcile = AsyncMock()
    form = AppealForm(controller, "game", 1)
    form.questions = {key: S(value="Test") for key in form.questions}
    interaction = S(
        guild_id=None,
        guild=None,
        user=member,
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await form.on_submit(interaction)
    guild.fetch_member.assert_awaited_once_with(1)
    rows = await store.pending()
    assert len(rows) == 1
    assert rows[0].review_channel_id == controller.config["review_channels"]["game"]
    assert "submitted" in interaction.followup.send.call_args.args[0]


async def test_dm_form_rejects_departed_members_and_other_users(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock, Mock

    import discord

    from tanos.appeals_ui import AppealForm, Appeals

    guild = S(
        fetch_member=AsyncMock(
            side_effect=discord.NotFound(S(status=404, reason="Not Found"), "Gone")
        )
    )
    controller = Appeals(
        S(databases=S(primary_sessions=store.sessions), get_guild=Mock(return_value=guild))
    )
    interaction = S(
        guild_id=None,
        guild=None,
        user=S(id=1, bot=False),
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    form = AppealForm(controller, "discord", 1)
    await form.on_submit(interaction)
    assert await store.pending() == []
    interaction.user.id = 2
    await form.on_submit(interaction)
    assert "another user" in interaction.followup.send.call_args.args[0]


async def test_conversation_answers_survive_restart_and_only_submit_after_final_answer(store):
    draft = await store.begin_draft(
        1,
        "game",
        {
            "discord_user_id": 1,
            "discord_username": "user",
            "username": "LinkedUser",
            "roblox_user_id": 123,
            "identity_status": "linked",
        },
        500,
    )
    assert draft.stage == "ban_reason"
    await store.set_prompt(1, 100)
    assert await store.answer(1, 101, "I broke a rule", {"game": 10}) is None
    restored = AppealStore(store.sessions)
    draft = await restored.draft(1)
    assert draft.stage == "appeal" and draft.snapshot["ban_reason"] == "I broke a rule"
    assert await restored.pending() == []
    await restored.set_prompt(1, 102)
    row = await restored.answer(1, 103, "I have learned from this", {"game": 10})
    assert row.snapshot["username"] == "LinkedUser" and row.snapshot["discord_user_id"] == 1
    assert row.snapshot["appeal"] == "I have learned from this"
    assert await restored.draft(1) is None
    assert await restored.answer(1, 103, "duplicate", {"game": 10}) is None


async def test_conversation_resume_type_conflicts_and_old_messages(store):
    await store.begin_draft(1, "game", {}, 500)
    await store.set_prompt(1, 100)
    assert await store.answer(1, 99, "Old DM", {"game": 10}) is None
    assert (await store.draft(1)).stage == "ban_reason"
    assert (await store.begin_draft(1, "game", {}, 500)).stage == "ban_reason"
    with pytest.raises(ValueError, match="in progress"):
        await store.begin_draft(1, "discord", {}, 500)
    await store.cancel_draft(1)
    assert await store.draft(1) is None


async def test_bloxlink_identity_is_automatic_and_profile_id_checked(store, monkeypatch):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    link = S(lookup=AsyncMock(return_value=123))
    controller = Appeals(
        S(databases=S(primary_sessions=store.sessions), promotions=S(bloxlink=link, http=None))
    )
    monkeypatch.setattr(
        "tanos.appeals_ui.public_json", AsyncMock(return_value={"id": 123, "name": "LinkedUser"})
    )
    data = await controller.identity(S(id=1, name="discorduser"))
    assert data["discord_user_id"] == 1 and data["discord_username"] == "discorduser"
    assert data["roblox_user_id"] == 123 and data["username"] == "LinkedUser"
    link.lookup.assert_awaited_once_with(1)
    monkeypatch.setattr(
        "tanos.appeals_ui.public_json", AsyncMock(return_value={"id": 999, "name": "WrongUser"})
    )
    with pytest.raises(RuntimeError):
        await controller.identity(S(id=1, name="discorduser"))
    link.lookup.side_effect = PermissionError("Unverified")
    data = await controller.identity(S(id=1, name="discorduser"))
    assert data["identity_status"] == "unverified" and "roblox_user_id" not in data


async def test_button_asks_ban_reason_as_dm_message_not_modal(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    controller = Appeals(S(databases=S(primary_sessions=store.sessions), proposal_sessions={}))
    controller.applicant = AsyncMock()
    controller.identity = AsyncMock(return_value={"username": "LinkedUser"})
    channel = S(id=500, send=AsyncMock(return_value=S(id=100)))
    source = S(guild_id=None, user=S(id=1), channel_id=500, channel=channel)
    await controller.begin_conversation(source, "game")
    assert channel.send.call_args.args[0] == "Why were you banned?"
    assert (await store.draft(1)).prompt_message_id == 100


async def test_dm_answer_advances_question_then_submits_and_cancel_works(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock, Mock

    from tanos.appeals_ui import Appeals

    guild = S(fetch_member=AsyncMock(return_value=S(id=1, bot=False)))
    controller = Appeals(
        S(databases=S(primary_sessions=store.sessions), get_guild=Mock(return_value=guild))
    )
    controller.reconcile = AsyncMock()
    await store.begin_draft(1, "game", {"username": "LinkedUser"}, 500)
    await store.set_prompt(1, 100)
    channel = S(id=500, send=AsyncMock(return_value=S(id=102)))
    message = S(
        id=101, guild=None, author=S(id=1, bot=False), channel=channel, content="I broke a rule"
    )
    assert await controller.receive_message(message)
    assert channel.send.call_args.args[0] == "Why should your ban be appealed?"
    message.id = 103
    message.content = "I have learned"
    await controller.receive_message(message)
    assert len(await store.pending()) == 1
    assert "submitted" in channel.send.call_args.args[0]
    await store.begin_draft(1, "discord", {}, 500)
    await store.set_prompt(1, 104)
    message.id = 105
    message.content = "cancel"
    await controller.receive_message(message)
    assert await store.draft(1) is None


def test_draft_migration_primary_only_roundtrip(monkeypatch):
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    spec = importlib.util.spec_from_file_location(
        "draft_migration", Path("migrations/versions/0017_appeal_drafts.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        monkeypatch.setattr(module.context, "get_x_argument", lambda **_: {"database": "ledger"})
        module.upgrade()
        assert sa.inspect(conn).get_table_names() == []
        monkeypatch.setattr(module.context, "get_x_argument", lambda **_: {"database": "primary"})
        module.upgrade()
        assert sa.inspect(conn).get_table_names() == ["appeal_drafts"]
        module.downgrade()
        assert sa.inspect(conn).get_table_names() == []
    engine.dispose()


async def test_denied_dm_footer_and_uncertain_send_recovery(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "discord", {}, 100)
    await store.decide(row.id, 2, False, "Reason")
    await store.patch(row.id, receipts={"stored_message_id": 600})
    dm = S(send=AsyncMock())
    bot = S(
        databases=S(primary_sessions=store.sessions),
        fetch_user=AsyncMock(return_value=S(create_dm=AsyncMock(return_value=dm))),
    )
    controller = Appeals(bot)
    controller.channel = AsyncMock(return_value=S())
    controller.existing_message = AsyncMock(return_value=None)
    await controller.reconcile(row.id)
    assert dm.send.call_args.kwargs["embed"].footer.text == "You may retry in 7 days"
    assert dm.send.call_args.kwargs["nonce"] == row.id.hex[:25]
    await store.patch(row.id, receipts={"notification": None}, delivered=False)
    dm.send.reset_mock()
    await controller.reconcile(row.id)
    dm.send.assert_not_awaited()
    assert (await store.get(row.id)).receipts["notification"] == "unconfirmed"


@pytest.mark.parametrize("kind,moderator", [("game", "Game"), ("discord", "Discord")])
async def test_approved_dm_is_only_processing_notice_with_correct_moderator(store, kind, moderator):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals, appeal_embed

    row = await store.submit(1, kind, {}, 100)
    row = await store.decide(row.id, 2, True)
    await store.patch(row.id, receipts={"stored_message_id": 600})
    dm = S(send=AsyncMock())
    controller = Appeals(
        S(
            databases=S(primary_sessions=store.sessions),
            fetch_user=AsyncMock(return_value=S(create_dm=AsyncMock(return_value=dm))),
        )
    )
    controller.channel = AsyncMock(side_effect=[S(), S()])
    controller.existing_message = AsyncMock(return_value=None)
    await controller.reconcile(row.id)
    note = dm.send.call_args.kwargs["embed"]
    assert note.title == f"{moderator} Ban Appeal Decision"
    assert (
        note.description
        == f"**Approved**\n\nPlease wait 24-48 hours for your unban to be processed, contact a Senior {moderator} Moderator+ if you are not unbanned within 48 hours."
    )
    assert "Reason:" not in note.description
    assert not note.footer.text
    assert all(f.name != "Reason" for f in appeal_embed(row).fields)


@pytest.mark.parametrize("ticket", [False, True])
async def test_approve_button_skips_reason_form_and_denial_keeps_it(store, ticket):
    import uuid
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals, ReviewView, TicketReviewView

    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.approve = AsyncMock()
    controller.authorize = AsyncMock()
    source = S(response=S(send_modal=AsyncMock()))
    identifier = uuid.uuid4()
    view = (
        TicketReviewView(controller, identifier) if ticket else ReviewView(controller, identifier)
    )
    await view.children[0].callback(source)
    source.response.send_modal.assert_not_awaited()
    assert controller.approve.await_count == 1
    await view.children[1].callback(source)
    assert source.response.send_modal.call_args.args[0].approved is False


async def test_direct_approval_rechecks_authority_and_saves_no_reason(store):
    from types import SimpleNamespace as S
    from unittest.mock import AsyncMock

    from tanos.appeals_ui import Appeals

    row = await store.submit(1, "game", {}, 100)
    controller = Appeals(S(databases=S(primary_sessions=store.sessions)))
    controller.authorize = AsyncMock(return_value=row)
    controller.reconcile = AsyncMock()
    source = S(user=S(id=2), response=S(defer=AsyncMock()), followup=S(send=AsyncMock()))
    await controller.approve(source, row.id, ticket=True)
    controller.authorize.assert_awaited_once_with(source, row.id, ticket=True)
    row = await store.get(row.id)
    assert row.state == "approved" and row.decision_reason is None
