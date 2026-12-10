from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import discord
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.background_checks import (
    BackgroundChecks,
    background_embed,
    discord_user_id,
    ensure_tracking,
    message_total,
    monarch_rank,
    record_message,
)
from tanos.models import ObservedMessage, PrimaryBase

COMMUNITY = 1084917060125069412
IOB = 1277992767313674394
USER = 476814540307431434
START = datetime(2026, 11, 1, 12, tzinfo=UTC)


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_counts_are_deduplicated_scoped_and_tracking_date_survives_restart(sessions):
    await ensure_tracking(sessions, COMMUNITY, START)
    await ensure_tracking(sessions, 2, START)
    await record_message(sessions, COMMUNITY, 1, USER, START)
    await record_message(sessions, COMMUNITY, 1, USER, START)
    await record_message(sessions, COMMUNITY, 2, USER + 1, START)
    await record_message(sessions, 2, 3, USER, START)
    assert await ensure_tracking(sessions, COMMUNITY, START + timedelta(days=5)) == START
    assert await message_total(sessions, COMMUNITY, USER) == (1, START)
    assert await message_total(sessions, COMMUNITY, USER + 2) == (0, START)
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ObservedMessage)) == 3


async def test_only_new_human_community_messages_are_observed(sessions):
    await ensure_tracking(sessions, COMMUNITY, START)
    bot = S(databases=S(primary_sessions=sessions))
    checks = BackgroundChecks(bot)
    checks.started_at = START
    message = S(
        guild=S(id=COMMUNITY),
        author=S(id=USER, bot=False),
        webhook_id=None,
        type=discord.MessageType.default,
        created_at=START,
        id=1,
    )
    await checks.observe(message)
    await checks.observe(message)
    message.id = 2
    message.author.bot = True
    await checks.observe(message)
    message.author.bot = False
    message.guild.id = IOB
    await checks.observe(message)
    message.guild.id = COMMUNITY
    message.webhook_id = 123
    await checks.observe(message)
    message.webhook_id = None
    message.created_at = START - timedelta(seconds=1)
    await checks.observe(message)
    message.created_at = START
    message.type = discord.MessageType.pins_add
    await checks.observe(message)
    assert await message_total(sessions, COMMUNITY, USER) == (1, START)


class Response:
    def __init__(self, status, data):
        self.status, self.data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.data


async def test_rank_uses_current_highest_monarch_role():
    from unittest.mock import Mock

    http = S(
        get=Mock(
            return_value=Response(
                200,
                {
                    "data": [
                        {
                            "group": {"id": 32586058},
                            "roles": [
                                {"rank": 3, "name": "Priority: D"},
                                {"rank": 4, "name": "Priority: C"},
                            ],
                        },
                    ]
                },
            )
        )
    )
    assert await monarch_rank(http, 123, 32586058) == "Class: C"
    http.get.return_value = Response(200, {"data": []})
    assert await monarch_rank(http, 123, 32586058) == "Not a Monarch Corporation member"
    assert "headers" not in http.get.call_args.kwargs


def test_report_shows_join_date_observed_counts_and_rank():
    member = S(id=USER, joined_at=START - timedelta(days=42))
    card = background_embed(member, 1234, START, "Priority: D", now=START)
    assert [field.name for field in card.fields] == [
        "Time in Monarch Corporation Server",
        "Messages Sent",
        "Current Rank",
        "Warnings",
        "Bans",
        "Miscellaneous Punishments",
    ]
    assert "42 days" in card.fields[0].value
    assert "1,234" in card.fields[1].value
    assert card.fields[2].value == "Class: D"
    assert not card.footer.text
    member.joined_at = None
    assert "unavailable" in background_embed(member, 0, START, "Unknown").fields[0].value


@pytest.mark.parametrize("reference", [str(USER), f"<@{USER}>", f"<@!{USER}>"])
def test_reference_accepts_discord_ids_and_mentions(reference):
    assert discord_user_id(reference) == USER


@pytest.mark.parametrize(
    "reference", ["username", "https://example.com", "0", "<@&476814540307431434>"]
)
def test_invalid_reference_is_rejected(reference):
    with pytest.raises(ValueError):
        discord_user_id(reference)


async def test_any_current_human_iob_member_can_post_community_report(
    sessions, monkeypatch
):
    await ensure_tracking(sessions, COMMUNITY, START)
    target = S(id=USER, joined_at=START - timedelta(days=30), bot=False)
    community = S(fetch_member=AsyncMock(return_value=target))
    bot = S(
        databases=S(primary_sessions=sessions),
        promotions=S(bloxlink=S(lookup=AsyncMock(return_value=123))),
        get_guild=lambda gid: community if gid == COMMUNITY else None,
    )
    checks = BackgroundChecks(bot)
    checks.http = S()
    requester = S(id=999, bot=False, roles=[])
    source = S(
        guild_id=IOB,
        guild=S(fetch_member=AsyncMock(return_value=requester)),
        user=requester,
        response=S(send_message=AsyncMock(), defer=AsyncMock()),
        followup=S(send=AsyncMock()),
        channel=S(send=AsyncMock()),
        edit_original_response=AsyncMock(),
    )
    monkeypatch.setattr(
        "tanos.background_checks.monarch_rank", AsyncMock(return_value="Priority: B")
    )
    monkeypatch.setattr("tanos.background_checks.roblox_outline", AsyncMock(return_value={}))
    monkeypatch.setattr("tanos.background_checks.alt_profile", AsyncMock(return_value={}))
    await checks.check(source, str(USER))
    community.fetch_member.assert_awaited_once_with(USER)
    assert source.guild.fetch_member.await_count == 2
    call = source.channel.send.call_args
    assert "ephemeral" not in call.kwargs
    assert len(call.kwargs["embeds"]) == 5
    source.followup.send.assert_not_awaited()
    source.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert call.kwargs["embeds"][1].fields[2].value == "Class: B"
    assert call.kwargs["allowed_mentions"].users is False
    source.guild_id = COMMUNITY
    community.fetch_member.reset_mock()
    await checks.check(source, str(USER))
    community.fetch_member.assert_not_awaited()
    source.response.send_message.assert_awaited_once()


async def test_unverified_account_still_returns_tenure_and_message_count(sessions):
    await ensure_tracking(sessions, COMMUNITY, START)
    target = S(id=USER, joined_at=START, bot=False)
    bot = S(
        databases=S(primary_sessions=sessions),
        promotions=S(bloxlink=S(lookup=AsyncMock(side_effect=PermissionError("Not verified")))),
        get_guild=lambda _: S(fetch_member=AsyncMock(return_value=target)),
    )
    checks = BackgroundChecks(bot)
    requester = S(id=999, bot=False)
    source = S(
        guild_id=IOB,
        guild=S(fetch_member=AsyncMock(return_value=requester)),
        user=requester,
        response=S(defer=AsyncMock()),
        followup=S(send=AsyncMock()),
        channel=S(send=AsyncMock()),
        edit_original_response=AsyncMock(),
    )
    await checks.check(source, str(USER))
    card = source.channel.send.call_args.kwargs["embeds"][1]
    assert "No Roblox account verified" in card.fields[2].value
    assert card.fields[1].value.startswith("0")


async def test_bgc_is_registered_only_in_iob_server():
    from tanos.bot import TanOSBot
    from tanos.config import Settings

    bot = TanOSBot(
        Settings(
            token="test",
            guild_id=1,
            primary_url="sqlite+aiosqlite:///:memory:",
            ledger_url="sqlite+aiosqlite:///:memory:",
        )
    )
    try:
        command = bot.tree.get_command("bgc", guild=discord.Object(id=IOB))
        assert command is not None and command.guild_only
        assert bot.tree.get_command("bgc") is None
        assert bot.tree.get_command("bgc", guild=discord.Object(id=COMMUNITY)) is None
        assert command.parameters[0].name == "user"
    finally:
        await bot.close()


def test_activity_migration_creates_and_removes_only_primary_tables(monkeypatch):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect

    path = Path("migrations/versions/0014_background_activity.py")
    spec = importlib.util.spec_from_file_location("activity_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            monkeypatch.setattr(
                module.context, "get_x_argument", lambda **kwargs: {"database": "ledger"}
            )
            module.upgrade()
            assert inspect(connection).get_table_names() == []
            monkeypatch.setattr(
                module.context, "get_x_argument", lambda **kwargs: {"database": "primary"}
            )
            module.upgrade()
            assert set(inspect(connection).get_table_names()) == {
                "message_tracking_scopes",
                "observed_messages",
            }
            assert inspect(connection).get_indexes("observed_messages")[0]["column_names"] == [
                "guild_id",
                "author_id",
            ]
            module.downgrade()
            assert inspect(connection).get_table_names() == []
    engine.dispose()


async def test_roblox_username_requires_unique_current_bloxlink_match(monkeypatch):
    target = S(id=USER, bot=False)
    other = S(id=USER + 1, bot=False)
    members = {USER: target, USER + 1: other}
    guild = S(fetch_member=AsyncMock(side_effect=lambda uid: members[uid]))
    link = S(reverse_lookup=AsyncMock(return_value=[USER]), lookup=AsyncMock(return_value=123))
    checks = BackgroundChecks(S(promotions=S(bloxlink=link)))
    checks.http = S()
    resolve = AsyncMock(return_value=(123, "RobloxUser"))
    monkeypatch.setattr("tanos.background_checks.resolve_username", resolve)
    member, roblox_id = await checks.resolve_member(guild, "RobloxUser")
    assert member is target and roblox_id == 123
    resolve.assert_awaited_once_with(checks.http, "RobloxUser")
    link.lookup.assert_awaited_once_with(USER)
    link.reverse_lookup.return_value = [USER, USER + 1]
    with pytest.raises(ValueError, match="multiple community members"):
        await checks.resolve_member(guild, "RobloxUser")
    link.lookup.return_value = 999
    with pytest.raises(ValueError, match="No current community member"):
        await checks.resolve_member(guild, "RobloxUser")
    link.reverse_lookup.return_value = []
    with pytest.raises(ValueError, match="No current community member"):
        await checks.resolve_member(guild, "RobloxUser")


async def test_roblox_prefix_and_discord_ids_remain_distinct(monkeypatch):
    target = S(id=USER, bot=False)
    guild = S(fetch_member=AsyncMock(return_value=target))
    link = S(reverse_lookup=AsyncMock(return_value=[USER]), lookup=AsyncMock(return_value=123))
    checks = BackgroundChecks(S(promotions=S(bloxlink=link)))
    checks.http = S()
    resolve = AsyncMock(return_value=(123, "123456789012345678"))
    monkeypatch.setattr("tanos.background_checks.resolve_username", resolve)
    assert await checks.resolve_member(guild, str(USER)) == (target, None)
    resolve.assert_not_awaited()
    assert await checks.resolve_member(guild, "roblox:123456789012345678") == (target, 123)
    resolve.assert_awaited_once_with(checks.http, "123456789012345678")
