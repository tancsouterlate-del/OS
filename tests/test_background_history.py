from datetime import UTC, datetime
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import discord
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.background_checks import background_embed, ensure_tracking, message_total, record_message
from tanos.background_history import ensure_cursor, history_summary, index_history_page
from tanos.dyno_records import dyno_records
from tanos.models import (
    DynoModerationRecord,
    MessageTrackingScope,
    PrimaryBase,
)

GUILD = 1084917060125069412
LOG = 1150131652731879484
HOOK = 1150132716482875496
DYNO = 155149108183695360
USER = 476814540307431434
OTHER = 891691140082966608
CONFIG = {
    "community_guild_id": GUILD,
    "dyno_log_channel_id": LOG,
    "dyno_webhook_ids": [HOOK],
    "dyno_bot_ids": [DYNO],
}
CREATED = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(PrimaryBase.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def message(mid, *, label=None, kind=None, channel=LOG, webhook=HOOK, author=DYNO, bot=True):
    embeds = []
    if label:
        embed = discord.Embed(description=f"<@!{USER}> Player")
        embed.set_author(name=label)
        embed.set_footer(text=f"ID: {USER}")
        embeds = [embed]
    if kind:
        embed = discord.Embed(title=f"{kind} | Case #42")
        embed.add_field(name="User", value=f"<@{USER}>")
        embeds = [embed]
    return S(
        id=mid,
        guild=S(id=GUILD),
        channel=S(id=channel),
        author=S(id=author, bot=bot),
        webhook_id=webhook,
        type=discord.MessageType.default,
        created_at=CREATED,
        embeds=embeds,
    )


def test_real_dyno_actions_and_reversals_are_distinguished():
    for label, kind in [
        ("Member Banned", "ban"),
        ("Member Warned", "warning"),
        ("Member Muted", "mute"),
        ("Member Timed Out", "timeout"),
    ]:
        rows = dyno_records(message(1, label=label), CONFIG)
        assert len(rows) == 1 and rows[0]["kind"] == kind and rows[0]["target_id"] == USER
    for label in [
        "Member Unbanned",
        "Member Unmuted",
        "Member Joined",
        "Member Left",
        "Message Deleted",
    ]:
        assert dyno_records(message(1, label=label), CONFIG) == []


def test_unknown_senders_wrong_channels_and_conflicting_identities_are_ignored():
    assert not dyno_records(message(1, label="Member Banned", webhook=999), CONFIG)
    assert not dyno_records(message(1, label="Member Banned", webhook=None, author=OTHER), CONFIG)
    assert not dyno_records(message(1, label="Member Banned", channel=999), CONFIG)
    item = message(1, label="Member Banned")
    item.embeds[0].set_footer(text=f"ID: {OTHER}")
    assert not dyno_records(item, CONFIG)
    item = message(1, label="ban")  # A username in the author slot is not an action.
    item.embeds[0].description = f"<@{USER}> was given the `Verified` role"
    assert not dyno_records(item, CONFIG)
    item.embeds[0].description = f"<@{USER}> was given the `Muted` role"
    assert dyno_records(item, CONFIG)[0]["kind"] == "mute"


async def test_history_recovers_old_messages_and_preserves_checkpoint_and_deduplication(sessions):
    await ensure_tracking(sessions, GUILD, datetime(2026, 11, 1, tzinfo=UTC))
    await ensure_cursor(sessions, GUILD, 100)
    await record_message(sessions, GUILD, 200, USER, CREATED)
    first = [
        message(mid, channel=100, webhook=None, author=USER, bot=False)
        for mid in range(200, 100, -1)
    ]
    assert not await index_history_page(sessions, GUILD, 100, first, CONFIG)
    saved = await ensure_cursor(sessions, GUILD, 100)
    assert saved.before_id == 101 and saved.latest_id == 200 and not saved.complete
    assert (await message_total(sessions, GUILD, USER))[0] == 100
    second = [message(mid, channel=100, webhook=None, author=USER, bot=False) for mid in [100, 99]]
    assert await index_history_page(sessions, GUILD, 100, second, CONFIG)
    new = [
        message(mid, channel=100, webhook=None, author=USER, bot=False) for mid in range(201, 206)
    ]
    await index_history_page(sessions, GUILD, 100, new, CONFIG)
    saved = await ensure_cursor(sessions, GUILD, 100)
    assert saved.complete and saved.before_id == 99 and saved.latest_id == 205
    assert (await message_total(sessions, GUILD, USER))[0] == 107


async def test_dyno_case_deduplication_and_punishment_counts(sessions):
    await ensure_tracking(sessions, GUILD)
    await ensure_cursor(sessions, GUILD, LOG)
    rows = [
        message(1, kind="Warn"),
        message(2, kind="Warn"),
        message(3, label="Member Banned"),
        message(4, label="Member Unbanned"),
        message(5, label="Member Timed Out"),
        message(6, label="Member Muted"),
    ]
    await index_history_page(sessions, GUILD, LOG, rows, CONFIG)
    await index_history_page(sessions, GUILD, LOG, rows, CONFIG)
    async with sessions.begin() as session:
        scope = await session.get(MessageTrackingScope, GUILD)
        scope.inventory_complete = True
    complete, counts = await history_summary(sessions, GUILD, LOG, USER)
    assert complete
    assert counts == {"warning": 1, "ban": 1, "timeout": 1, "mute": 1, "complete": True}
    async with sessions() as session:
        assert await session.scalar(select(func.count()).select_from(DynoModerationRecord)) == 4
    assert (await message_total(sessions, GUILD, USER))[0] == 0


async def test_failed_page_rolls_back_data_and_checkpoint(sessions, monkeypatch):
    await ensure_tracking(sessions, GUILD)
    await ensure_cursor(sessions, GUILD, 100)
    monkeypatch.setattr(
        "tanos.background_history.save_mod_records",
        AsyncMock(side_effect=RuntimeError("Database unavailable")),
    )
    with pytest.raises(RuntimeError):
        await index_history_page(
            sessions,
            GUILD,
            100,
            [message(1, channel=100, webhook=None, author=USER, bot=False)],
            CONFIG,
        )
    saved = await ensure_cursor(sessions, GUILD, 100)
    assert saved.before_id == saved.latest_id == 0 and not saved.complete
    assert (await message_total(sessions, GUILD, USER))[0] == 0


def test_general_information_fields_show_values_without_scan_text():
    member = S(id=USER, joined_at=CREATED, timed_out_until=None)
    counts = {"warning": 2, "ban": 1, "timeout": 3, "mute": 4, "complete": False}
    card = background_embed(member, 500, CREATED, "Priority: B", moderation=counts)
    assert card.title == "General Information"
    fields = {field.name: field.value for field in card.fields}
    assert list(fields) == [
        "Time in Monarch Corporation Server",
        "Messages Sent",
        "Current Rank",
        "Warnings",
        "Bans",
        "Miscellaneous Punishments",
    ]
    assert fields["Messages Sent"] == "500"
    assert fields["Warnings"] == "2"
    assert fields["Bans"] == "1"
    assert (
        "3 timeouts" in fields["Miscellaneous Punishments"]
        and "4 mutes" in fields["Miscellaneous Punishments"]
    )
    assert "Tracking since" not in fields["Messages Sent"]
    assert "scan" not in str(card.to_dict()).lower()
    assert not card.footer.text


def test_history_migration_preserves_tracking_start_and_can_downgrade(monkeypatch):
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path("migrations/versions/0015_community_history.py")
    spec = importlib.util.spec_from_file_location("history_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "CREATE TABLE message_tracking_scopes (guild_id BIGINT PRIMARY KEY, started_at DATETIME NOT NULL)"
            )
        )
        connection.execute(
            sa.text("INSERT INTO message_tracking_scopes VALUES (1, '2026-11-01 12:00:00')")
        )
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            monkeypatch.setattr(
                module.context, "get_x_argument", lambda **kwargs: {"database": "primary"}
            )
            module.upgrade()
            tables = sa.inspect(connection).get_table_names()
            assert "community_history_cursors" in tables and "dyno_moderation_records" in tables
            assert (
                connection.scalar(sa.text("SELECT inventory_complete FROM message_tracking_scopes"))
                == 0
            )
            assert (
                connection.scalar(sa.text("SELECT started_at FROM message_tracking_scopes"))
                == "2026-11-01 12:00:00"
            )
            module.downgrade()
            assert sa.inspect(connection).get_table_names() == ["message_tracking_scopes"]
    engine.dispose()


async def test_source_unavailable_is_not_reported_as_no_punishments(sessions):
    from tanos.models import CommunityHistoryCursor

    await ensure_tracking(sessions, GUILD)
    await ensure_cursor(sessions, GUILD, LOG)
    async with sessions.begin() as session:
        cursor = await session.get(CommunityHistoryCursor, LOG)
        cursor.error = "History unavailable"
    complete, moderation = await history_summary(sessions, GUILD, LOG, USER)
    assert not complete and moderation is None


async def test_worker_resumes_backwards_then_recovers_newer_messages(sessions):
    from unittest.mock import Mock

    from tanos.background_history import CommunityHistory
    from tanos.models import CommunityHistoryCursor

    class Page:
        def __init__(self, rows):
            self.rows = rows

        def __aiter__(self):
            async def generate():
                for row in self.rows:
                    yield row

            return generate()

    await ensure_tracking(sessions, GUILD)
    await ensure_cursor(sessions, GUILD, 100)
    old = [
        message(mid, channel=100, webhook=None, author=USER, bot=False)
        for mid in range(200, 100, -1)
    ]
    await index_history_page(sessions, GUILD, 100, old, CONFIG)
    channel = S(
        id=100,
        history=Mock(
            return_value=Page([message(100, channel=100, webhook=None, author=USER, bot=False)])
        ),
    )
    worker = CommunityHistory(S(), sessions, CONFIG)
    await worker.scan(channel)
    assert channel.history.call_args.kwargs["before"].id == 101
    assert channel.history.call_args.kwargs["oldest_first"] is False
    async with sessions.begin() as session:
        cursor = await session.get(CommunityHistoryCursor, 100)
        cursor.retry_at = None
    channel.history.return_value = Page(
        [message(201, channel=100, webhook=None, author=USER, bot=False)]
    )
    await worker.scan(channel)
    assert channel.history.call_args.kwargs["after"].id == 200
    assert channel.history.call_args.kwargs["oldest_first"] is True
    assert (await message_total(sessions, GUILD, USER))[0] == 102
    await worker.scan(channel)
    assert channel.history.call_count == 2  # Completed channels are rate-paced.
