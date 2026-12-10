from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import PrimaryBase, Suggestion
from tanos.suggestions import (
    ReviewView,
    SuggestionController,
    load_config,
    save_response,
    suggestion_embed,
)


@pytest.fixture
async def setup():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(PrimaryBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    bot = S(databases=S(primary_sessions=sessions), add_view=Mock())
    controller = SuggestionController(bot)
    controller.mark_forwarded = AsyncMock()
    data = dict(controller.config, body="Suggestion", author_id=99, attachments=[], yes_count=10)
    async with sessions.begin() as session:
        session.add(Suggestion(message_id=123, snapshot=data, state="pending"))
    yield controller, sessions, data
    await engine.dispose()


async def test_review_and_featured_receipts_prevent_duplicate_delivery(setup):
    controller, sessions, data = setup
    channel = S(send=AsyncMock(return_value=S(id=456)))
    controller.channel = AsyncMock(return_value=channel)
    await controller.deliver(123)
    await controller.deliver(123)
    channel.send.assert_awaited_once()
    controller.mark_forwarded.assert_awaited_once_with(123)
    await save_response(
        sessions,
        123,
        1,
        set(data["review_role_ids"]),
        data["dev_guild_id"],
        data["review_channel_id"],
        456,
        "We will build this.",
    )
    channel.send.return_value = S(id=789)
    await controller.deliver(123, featured=True)
    await controller.deliver(123, featured=True)
    assert channel.send.await_count == 2
    async with sessions() as session:
        item = await session.get(Suggestion, 123)
    assert item.state == "published" and item.featured_message_id == 789 and item.reviewer_id == 1


async def test_uncertain_send_freezes_without_retry(setup):
    controller, sessions, _ = setup
    channel = S(send=AsyncMock(side_effect=RuntimeError("unknown delivery")))
    controller.channel = AsyncMock(return_value=channel)
    with pytest.raises(RuntimeError):
        await controller.deliver(123)
    await controller.deliver(123)
    channel.send.assert_awaited_once()
    controller.mark_forwarded.assert_not_awaited()
    async with sessions() as session:
        assert (await session.get(Suggestion, 123)).state == "review_uncertain"


async def test_response_requires_fresh_roles_and_original_message(setup):
    _, sessions, data = setup
    async with sessions.begin() as session:
        item = await session.get(Suggestion, 123)
        item.state, item.review_message_id = "review", 456
    with pytest.raises(PermissionError, match="roles"):
        await save_response(
            sessions,
            123,
            1,
            set(),
            data["dev_guild_id"],
            data["review_channel_id"],
            456,
            "response",
        )
    with pytest.raises(PermissionError, match="original"):
        await save_response(
            sessions,
            123,
            1,
            set(data["review_role_ids"]),
            data["dev_guild_id"],
            data["review_channel_id"],
            999,
            "response",
        )
    with pytest.raises(ValueError):
        await save_response(
            sessions,
            123,
            1,
            set(data["review_role_ids"]),
            data["dev_guild_id"],
            data["review_channel_id"],
            456,
            " ",
        )


async def test_preflight_failure_keeps_retryable_pending(setup):
    controller, sessions, _ = setup
    controller.channel = AsyncMock(side_effect=ValueError("wrong server"))
    with pytest.raises(ValueError):
        await controller.deliver(123)
    async with sessions() as session:
        assert (await session.get(Suggestion, 123)).state == "pending"


async def test_threshold_counts_distinct_humans_only(setup):
    controller, sessions, data = setup
    async with sessions.begin() as session:
        (await session.get(Suggestion, 123)).state = "collecting"

    async def users(limit=None):
        for identifier in range(10):
            yield S(id=identifier, bot=False)
        yield S(id=0, bot=False)
        yield S(id=999, bot=True)

    message = S(
        content="Updated suggestion",
        attachments=[],
        reactions=[S(emoji=S(id=data["yes_emoji_id"]), users=users)],
    )
    controller.channel = AsyncMock(return_value=S(fetch_message=AsyncMock(return_value=message)))
    controller.seed = AsyncMock()
    controller.deliver = AsyncMock()
    await controller.collect(123)
    async with sessions() as session:
        item = await session.get(Suggestion, 123)
    assert item.state == "pending" and item.snapshot["yes_count"] == 10
    assert item.snapshot["body"] == "Updated suggestion"
    controller.deliver.assert_awaited_once_with(123)


async def test_persistent_review_and_embed_limits(setup):
    controller, _, data = setup
    assert ReviewView(controller, 123).is_persistent()
    assert ReviewView(controller, 123, disabled=True).children[0].disabled
    item = S(
        message_id=123,
        snapshot=dict(data, body="a" * 4000, attachments=["https://example.com/" + "b" * 400]),
        response="c" * 4000,
        reviewer_id=1,
    )
    assert sum(len(embed) for embed in suggestion_embed(item, featured=True)) < 6000
    assert "1084917356419096647/123" in suggestion_embed(item)[0].description


def test_config_is_user_destination_and_reviewer_role():
    config = load_config()
    assert config["review_role_ids"] == [1086787085131845722]
    assert config["threshold"] == 10
    assert config["featured_channel_id"] == 1370158487312662529


@pytest.mark.parametrize(
    "decision, colour, result",
    [
        ("approved", 0x57F287, "<:approved:1280928878369439807> Approved"),
        ("denied", 0xED4245, "❌ Denied"),
    ],
)
async def test_branded_feedback_layout_matches_result(setup, decision, colour, result):
    _, _, data = setup
    item = S(
        message_id=123,
        snapshot=dict(
            data,
            decision=decision,
            reviewer_label="Head Developer",
            attachments=["https://example.com/image.png"],
        ),
        response="Planned.",
        reviewer_id=42,
    )
    embed = suggestion_embed(item, featured=True)[0]
    assert embed.title == "SUGGESTION" and embed.colour.value == colour
    assert embed.author.name == "[:] MONARCH CORPORATION"
    assert embed.thumbnail.url == "attachment://monarch.png"
    assert embed.description.startswith(data["body"] + "\n\n")
    assert [field.name for field in embed.fields] == [
        "SUGGESTED BY",
        "DEVELOPER RESPONSE",
        "RESULT",
    ]
    assert embed.fields[1].value == "Planned."
    assert embed.fields[2].value == result
    assert embed.image.url == "https://example.com/image.png"
    assert suggestion_embed(item)[0].to_dict() == embed.to_dict()


async def test_denial_is_saved_and_published_without_becoming_approval(setup):
    controller, sessions, data = setup
    channel = S(send=AsyncMock(return_value=S(id=456)))
    controller.channel = AsyncMock(return_value=channel)
    await controller.deliver(123)
    await save_response(
        sessions,
        123,
        1,
        set(data["review_role_ids"]),
        data["dev_guild_id"],
        data["review_channel_id"],
        456,
        "Not planned.",
        decision="denied",
        reviewer_label="Head Developer",
    )
    await controller.deliver(123, featured=True)
    embed = channel.send.call_args.kwargs["embeds"][0]
    assert embed.colour.value == 0xED4245
    assert embed.fields[-1].value == "❌ Denied"
    assert len(channel.send.call_args.kwargs["files"]) == 1
    async with sessions() as session:
        assert (await session.get(Suggestion, 123)).snapshot["decision"] == "denied"


async def test_posted_game_and_suggestion_text_are_preserved(setup):
    _, _, data = setup
    body = "Game: Another Game\nSuggestion: Add a new map."
    item = S(message_id=123, snapshot=dict(data, body=body), response=None, reviewer_id=None)
    description = suggestion_embed(item)[0].description
    assert description.startswith(body + "\n\n")
    assert description.count("Game:") == 1
    assert description.count("Suggestion:") == 1
    assert "Monarch" not in description
    item.snapshot = dict(data, body="Game:\nSuggestion:")
    assert suggestion_embed(item)[0].description.startswith("Game:\nSuggestion:\n\n")


async def test_bug_report_acknowledges_and_forwards_without_votes(setup):
    controller, sessions, _ = setup
    bugs = SuggestionController(controller.bot, "config/bugs.json")
    dev_channel = S(send=AsyncMock(return_value=S(id=555)))
    bugs.channel = AsyncMock(return_value=dev_channel)
    message = S(
        id=789,
        author=S(id=9, bot=False),
        guild=S(id=bugs.config["community_guild_id"]),
        channel=S(id=bugs.config["suggestion_channel_id"]),
        content="Game: Test Game\nBug: Cannot join.",
        attachments=[],
        reactions=[],
        add_reaction=AsyncMock(),
    )
    await bugs.on_message(message)
    message.add_reaction.assert_awaited_once_with("🐛")
    dev_channel.send.assert_awaited_once()
    embed = dev_channel.send.call_args.kwargs["embeds"][0]
    assert embed.title == "BUG REPORT" and embed.description.startswith(message.content)
    assert embed.colour.value == 0xED4245
    assert embed.author.name == "[:] MONARCH CORPORATION - bug-reports"
    assert "Jump to report" in embed.description
    assert dev_channel.send.call_args.kwargs["view"].children[0].label == "Mark as Fixed"
    async with sessions() as session:
        item = await session.get(Suggestion, 789)
    assert item.state == "review" and item.snapshot["yes_count"] == 0
    await bugs.on_message(message)
    assert dev_channel.send.await_count == 1


async def test_bug_response_publishes_fixed_result_and_records_developer(setup):
    controller, sessions, _ = setup
    bugs = SuggestionController(controller.bot, "config/bugs.json")
    data = dict(bugs.config, body="Bug details", author_id=9, attachments=[], yes_count=0)
    async with sessions.begin() as session:
        session.add(
            Suggestion(message_id=789, snapshot=data, state="review", review_message_id=555)
        )
    with pytest.raises(PermissionError):
        await save_response(
            sessions,
            789,
            1,
            set(),
            data["dev_guild_id"],
            data["review_channel_id"],
            555,
            "Fixed.",
            decision="fixed",
        )
    await save_response(
        sessions,
        789,
        1,
        set(data["review_role_ids"]),
        data["dev_guild_id"],
        data["review_channel_id"],
        555,
        "Fixed the join issue.",
        decision="fixed",
    )
    channel = S(send=AsyncMock(return_value=S(id=999)))
    bugs.channel = AsyncMock(return_value=channel)
    await bugs.deliver(789, featured=True)
    await bugs.deliver(789, featured=True)
    channel.send.assert_awaited_once()
    embed = channel.send.call_args.kwargs["embeds"][0]
    assert embed.title == "✅ BUG FIXED" and embed.colour.value == 0x57F287
    assert embed.fields[0].name == "REPORTED BY"
    assert embed.fields[1].name == "FIXED BY" and embed.fields[1].value == "<@1>"
    assert "Fixed the join issue." in embed.fields[2].value
    assert not any(field.name == "RESULT" for field in embed.fields)
    async with sessions() as session:
        item = await session.get(Suggestion, 789)
        suggestion = await session.get(Suggestion, 123)
    assert item.state == "published" and item.featured_message_id == 999
    assert suggestion.state == "pending"


async def test_bug_and_suggestion_sources_are_distinct(setup):
    controller, _, _ = setup
    bugs = SuggestionController(controller.bot, "config/bugs.json")
    message = S(
        author=S(bot=False),
        guild=S(id=controller.config["community_guild_id"]),
        channel=S(id=controller.config["suggestion_channel_id"]),
    )
    await bugs.on_message(message)
    assert bugs.config["review_channel_id"] == 1408840563679039548
    assert bugs.config["featured_channel_id"] == 1084917360642773153


async def test_restore_scopes_channel_ids_without_integer_overflow(setup):
    from unittest.mock import patch

    from sqlalchemy.dialects import postgresql

    controller, sessions, _ = setup
    async with sessions.begin() as session:
        item = await session.get(Suggestion, 123)
        item.state, item.review_message_id = "review", 456
    captured = []
    original = sessions.class_.scalars

    async def scalars(session, statement, *args, **kwargs):
        captured.append(str(statement.compile(dialect=postgresql.dialect())))
        return await original(session, statement, *args, **kwargs)

    async def idle():
        return

    controller.run = idle
    with patch.object(sessions.class_, "scalars", scalars):
        await controller.restore()
    await controller.task
    assert "AS BIGINT" in captured[0]
    assert "AS INTEGER" not in captured[0]
    controller.bot.add_view.assert_called_once()


async def test_forwarded_reaction_requires_receipt_and_is_idempotent(setup):
    controller, sessions, _ = setup
    source = S(reactions=[], add_reaction=AsyncMock())
    controller.channel = AsyncMock(return_value=S(fetch_message=AsyncMock(return_value=source)))
    await SuggestionController.mark_forwarded(controller, 123)
    source.add_reaction.assert_not_awaited()
    async with sessions.begin() as session:
        item = await session.get(Suggestion, 123)
        item.state, item.review_message_id = "review", 456
    await SuggestionController.mark_forwarded(controller, 123)
    await SuggestionController.mark_forwarded(controller, 123)
    source.add_reaction.assert_awaited_once()
    assert source.add_reaction.call_args.args[0].id == 1507168527227027456
    async with sessions() as session:
        assert (await session.get(Suggestion, 123)).snapshot["forwarded_reaction_added"]
