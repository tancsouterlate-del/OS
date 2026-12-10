from datetime import UTC, datetime
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.models import (
    LedgerBase,
    PrimaryBase,
    Proposal,
    Publication,
    PublicationDelivery,
    PublicationRequest,
    Transition,
)
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE
from tanos.publication import approve, canonical_snapshot, final_publishable, process_publication
from tanos.publication_ui import PublicationController, PublishView


@pytest.fixture
async def databases():
    engines = [create_async_engine("sqlite+aiosqlite:///:memory:") for _ in range(2)]
    for engine, base in zip(engines, (PrimaryBase, LedgerBase), strict=True):
        async with engine.begin() as connection:
            await connection.run_sync(base.metadata.create_all)
    yield tuple(async_sessionmaker(engine, expire_on_commit=False) for engine in engines)
    for engine in engines:
        await engine.dispose()


async def storage(primary, area="main_boa", status="passed", type_key="motion"):
    async with primary.begin() as session:
        proposal = Proposal(
            guild_id=1,
            area=area,
            origin_area="security",
            author_id=2,
            title="Title",
            body="Body",
            proposal_type=type_key,
            status=status,
            motion_number=1,
        )
        session.add(proposal)
        await session.flush()
        job = Transition(
            proposal_id=proposal.id,
            area=area,
            snapshot={
                "guild_id": 1,
                "area": area,
                "origin_area": "security",
                "author_id": 2,
                "title": "Title",
                "body": "Body",
                "proposal_type": type_key,
                "status": status,
                "motion_number": 1,
                "attachment_links": [],
                "approve_count": 3,
                "reject_count": 0,
                "created_at": datetime.now(UTC).isoformat(),
            },
            source_channel_id=20,
            source_message_id=30,
            storage_channel_id=40,
            storage_message_id=50,
            storage_state="posted",
            activated=True,
            deleted=True,
        )
        session.add(job)
    return job


async def approval(primary, job, **overrides):
    values = {
        "actor_id": 9,
        "roles": {OVERWATCH},
        "guild_id": 1,
        "channel_id": 40,
        "message_id": 50,
        "community_guild_id": 100,
        "community_channel_id": 200,
    }
    values.update(overrides)
    return await approve(primary, job.id, **values)


async def test_approval_ledger_then_send_and_replay_does_not_duplicate(databases):
    primary, ledger = databases
    job = await storage(primary)
    request = await approval(primary, job)
    assert (await approval(primary, job, actor_id=10)).id == request.id

    async def send(item):
        # Approval content must already be independently durable before public delivery.
        async with ledger() as session:
            record = await session.get(Publication, item.id)
            assert record.approved_by == 9
            assert record.content_sha256 == canonical_snapshot(item)[1]
            assert (await session.get(PublicationDelivery, item.id)).state == "sending"
        return 300

    sender = AsyncMock(side_effect=send)
    result = await process_publication(
        primary, ledger, request.id, preflight=AsyncMock(), send=sender
    )
    assert result.state == "published" and result.message_id == 300
    await process_publication(primary, ledger, request.id, preflight=AsyncMock(), send=sender)
    sender.assert_awaited_once()
    async with primary() as session:
        assert (await session.get(PublicationRequest, request.id)).state == "published"
    async with ledger() as session:
        assert await session.scalar(select(func.count()).select_from(Publication)) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"roles": {REPRESENTATIVE}},
        {"roles": set()},
        {"guild_id": 99},
        {"message_id": 99},
        {"community_guild_id": 1},
    ],
)
async def test_unauthorized_approval_cannot_create_request(databases, changes):
    primary, _ = databases
    job = await storage(primary)
    with pytest.raises((PermissionError, ValueError)):
        await approval(primary, job, **changes)
    async with primary() as session:
        assert await session.scalar(select(func.count()).select_from(PublicationRequest)) == 0


@pytest.mark.parametrize(
    "area,status,type_key",
    [
        ("security", "passed", "motion"),
        ("main_boa", "failed", "motion"),
        ("main_boa", "passed", "private"),
        ("class_x", "passed", "secret"),
    ],
)
async def test_interim_failed_and_restricted_proposals_cannot_publish(
    databases, area, status, type_key
):
    primary, _ = databases
    job = await storage(primary, area, status, type_key)
    with pytest.raises(PermissionError):
        await approval(primary, job)


async def test_class_x_pass_is_publishable(databases):
    primary, _ = databases
    assert await approval(primary, await storage(primary, area="class_x"))


async def test_uncertain_delivery_never_retries_send(databases):
    primary, ledger = databases
    request = await approval(primary, await storage(primary))
    sender = AsyncMock(side_effect=TimeoutError("unknown delivery"))
    result = await process_publication(
        primary, ledger, request.id, preflight=AsyncMock(), send=sender
    )
    assert result.state == "uncertain"
    await process_publication(primary, ledger, request.id, preflight=AsyncMock(), send=sender)
    sender.assert_awaited_once()


async def test_permission_preflight_failure_preserves_pending_approval_without_send(databases):
    primary, ledger = databases
    request = await approval(primary, await storage(primary))
    sender = AsyncMock()
    with pytest.raises(ValueError):
        await process_publication(
            primary,
            ledger,
            request.id,
            preflight=AsyncMock(side_effect=ValueError("missing channel permission")),
            send=sender,
        )
    sender.assert_not_awaited()
    async with ledger() as session:
        assert (await session.get(PublicationDelivery, request.id)).state == "pending"


async def test_ledger_confirmation_repairs_primary_after_crash_without_reposting(databases):
    primary, ledger = databases
    request = await approval(primary, await storage(primary))
    await process_publication(
        primary, ledger, request.id, preflight=AsyncMock(), send=AsyncMock(return_value=300)
    )
    async with primary.begin() as session:
        item = await session.get(PublicationRequest, request.id)
        item.state, item.message_id = "pending", None
    sender = AsyncMock()
    result = await process_publication(
        primary, ledger, request.id, preflight=AsyncMock(), send=sender
    )
    assert result.state == "published" and result.message_id == 300
    sender.assert_not_awaited()


async def test_proposal_invalidated_after_approval_cannot_send(databases):
    primary, ledger = databases
    request = await approval(primary, await storage(primary))
    async with primary.begin() as session:
        item = await session.get(Proposal, request.proposal_id)
        item.status = "vetoed"
    sender = AsyncMock()
    with pytest.raises(PermissionError):
        await process_publication(primary, ledger, request.id, preflight=AsyncMock(), send=sender)
    sender.assert_not_awaited()


async def test_publish_button_restores_and_disables_once_published(databases):
    import uuid

    key = uuid.uuid4()
    view = PublishView(S(), key)
    assert view.is_persistent()
    assert view.children[0].custom_id == PublishView(S(), key).children[0].custom_id
    assert PublishView(S(), key, "published").children[0].disabled
    assert not final_publishable("main_boa", "passed", "private")


async def test_ledger_failure_prevents_external_send(databases, monkeypatch):
    primary, ledger = databases
    request = await approval(primary, await storage(primary))
    monkeypatch.setattr(
        "tanos.publication.ensure_ledger", AsyncMock(side_effect=SQLAlchemyError("unavailable"))
    )
    sender = AsyncMock()
    with pytest.raises(SQLAlchemyError):
        await process_publication(primary, ledger, request.id, preflight=AsyncMock(), send=sender)
    sender.assert_not_awaited()


async def test_current_role_is_checked_before_community_access(databases):
    import uuid

    bot = S(settings=S(guild_id=1), publisher=S(destination=AsyncMock()))
    interaction = S(
        guild_id=1,
        user=S(id=9, bot=False),
        guild=S(fetch_member=AsyncMock(return_value=S(id=9, roles=[S(id=REPRESENTATIVE)]))),
        response=S(defer=AsyncMock(), send_message=AsyncMock()),
        followup=S(send=AsyncMock()),
    )
    await PublishView(bot, uuid.uuid4()).publish(interaction)
    bot.publisher.destination.assert_not_awaited()
    assert "Class-X Overwatch" in interaction.response.send_message.call_args.args[0]


async def test_destination_channel_must_belong_to_community_server(databases):
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild = S(id=999)
    bot = S(
        settings=S(guild_id=1, community_guild_id=100, community_channel_id=200),
        fetch_channel=AsyncMock(return_value=channel),
    )
    with pytest.raises(ValueError, match="configured community server"):
        await PublicationController(bot).destination()


@pytest.mark.parametrize("role", [OVERWATCH, ADMINISTRATOR])
async def test_publish_prompts_before_approval(databases, role):
    import uuid

    bot = S(settings=S(guild_id=1), publisher=S(destination=AsyncMock()))
    interaction = S(
        guild_id=1,
        user=S(id=9, bot=False),
        guild=S(fetch_member=AsyncMock(return_value=S(id=9, roles=[S(id=role)]))),
        response=S(send_message=AsyncMock()),
    )
    await PublishView(bot, uuid.uuid4()).publish(interaction)
    interaction.response.send_message.assert_awaited_once()
    dropdown = interaction.response.send_message.call_args.kwargs["view"].children[0]
    assert [option.label for option in dropdown.options] == ["@everyone", "@here", "No one"]
    bot.publisher.destination.assert_not_awaited()


async def test_ping_choices_are_explicit_and_resolved_in_community():
    from tanos.publication_ui import publication_mentions, resolve_ping

    role_id = 120000000000000000
    guild = S(
        id=100,
        fetch_roles=AsyncMock(return_value=[S(id=role_id, name="Security")]),
        fetch_member=AsyncMock(),
    )
    ping = await resolve_ping(guild, "Security")
    assert publication_mentions({"ping": ping}) == f"<@&{role_id}>"
    assert publication_mentions({"ping": await resolve_ping(guild, "none")}) is None
    assert publication_mentions({"ping": await resolve_ping(guild, "@everyone")}) == "@everyone"
    assert publication_mentions({"ping": await resolve_ping(guild, "@here")}) == "@here"
    with pytest.raises(ValueError):
        await resolve_ping(guild, "unknown role")


async def test_administrator_can_approve_community_publication(databases):
    primary, _ = databases
    request = await approval(primary, await storage(primary), roles={ADMINISTRATOR})
    assert request.approved_by == 9
