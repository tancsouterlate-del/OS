import time
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from tanos.bot import TanOSBot
from tanos.config import AREA_ROLES
from tanos.policy import REPRESENTATIVE
from tanos.proposal_chat import LinksModal, ProposalDMView


def dm_interaction(**overrides):
    values = {
        "guild_id": None,
        "channel_id": 42,
        "user": S(id=2),
        "response": S(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
        "followup": S(send=AsyncMock()),
    }
    values.update(overrides)
    return S(**values)


async def test_revoked_role_denies_using_original_server():
    guild = S(id=1, fetch_member=AsyncMock(return_value=S(roles=[])))
    bot = S(get_guild=Mock(return_value=guild), settings=S(guild_id=1), fetch_channel=AsyncMock())
    view = ProposalDMView(bot, 1, 2, 10, ["security"])
    view.dm_channel_id = 42
    view.state = "ready"
    view.type_key, view.title, view.body = "motion", "Title", "Body"
    interaction = dm_interaction()
    await view.submit_button(interaction)
    bot.get_guild.assert_called_once_with(1)
    guild.fetch_member.assert_awaited_once_with(2)
    bot.fetch_channel.assert_not_awaited()
    assert "current roles" in interaction.followup.send.call_args.args[0]


@pytest.mark.parametrize("changes", [{"guild_id": 1}, {"user": S(id=3)}, {"channel_id": 43}])
async def test_session_is_bound_to_owner_and_dm(changes):
    bot = S(get_guild=Mock())
    view = ProposalDMView(bot, 1, 2, 10, ["security"])
    view.dm_channel_id = 42
    assert not await view.interaction_check(dm_interaction(**changes))
    bot.get_guild.assert_not_called()


async def test_expired_session_denies_without_database_access():
    view = ProposalDMView(S(), 1, 2, 10, ["security"])
    view.dm_channel_id = 42
    view.expires_at = time.monotonic() - 1
    assert not await view.interaction_check(dm_interaction())


async def test_multiple_departments_have_no_default():
    view = ProposalDMView(S(), 1, 2, 10, ["security", "research"])
    assert view.area is None
    assert len(view.children) == 8


async def test_type_buttons_have_no_default():
    view = ProposalDMView(S(), 1, 2, 10, ["security"])
    assert view.type_key is None
    assert [field.label for field in view.children] == [
        "Rank",
        "Motion",
        "Law",
        "Secret",
        "Private",
        "Recommendation",
        "Cancel",
    ]


async def test_title_and_body_are_collected_as_dm_messages():
    bot = S(proposal_sessions={})
    view = ProposalDMView(bot, 1, 2, 10, ["security"])
    view.dm_channel_id = 42
    channel = S(id=42, send=AsyncMock(return_value=S(edit=AsyncMock())))
    interaction = dm_interaction(channel=channel)
    await view.choose_type(interaction, "recommendation")
    assert view.state == "title"
    message = S(guild=None, author=S(id=2, bot=False), channel=channel, content="Improve coverage")
    await view.receive_message(message)
    assert view.title == "[R] Improve coverage" and view.state == "body"
    message.content = "This is my proposal body"
    await view.receive_message(message)
    assert view.body == message.content and view.state == "ready"
    assert [button.label for button in view.children] == ["Add links", "Submit proposal", "Cancel"]


async def test_dm_messages_from_other_users_or_server_are_ignored():
    view = ProposalDMView(S(), 1, 2, 10, ["security"])
    view.dm_channel_id, view.state, view.type_key = 42, "title", "motion"
    for message in (
        S(guild=S(), author=S(id=2, bot=False), channel=S(id=42)),
        S(guild=None, author=S(id=3, bot=False), channel=S(id=42)),
    ):
        await view.receive_message(message)
    assert view.title == "" and view.state == "title"


async def test_links_popup_only_collects_links():
    view = ProposalDMView(S(), 1, 2, 10, ["security"])
    view.dm_channel_id, view.state = 42, "ready"
    modal = LinksModal(view)
    assert len(modal.children) == 1
    modal.links._value = "https://example.com/evidence"
    await modal.on_submit(dm_interaction())
    assert view.links == "https://example.com/evidence"


async def test_blocked_dm_does_not_start_submission():
    response = S(status=403, reason="Forbidden")
    member = S(
        id=2,
        roles=[S(id=REPRESENTATIVE), S(id=AREA_ROLES["security"])],
        create_dm=AsyncMock(side_effect=discord.Forbidden(response, "DM blocked")),
    )
    bot = S(allowed=AsyncMock(return_value=True), promotions=S(drafts={}))
    interaction = dm_interaction(
        guild_id=1, guild=S(fetch_member=AsyncMock(return_value=member)), id=10
    )
    await TanOSBot.propose_command(bot, interaction)
    assert "allow direct messages" in interaction.followup.send.call_args.args[0]
