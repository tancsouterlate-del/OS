import hashlib
import json

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from tanos.models import (
    AuditEvent,
    Proposal,
    Publication,
    PublicationDelivery,
    PublicationRequest,
    Transition,
)
from tanos.policy import is_class_x
from tanos.proposal_types import community_publishable


def final_publishable(area, status, type_key):
    return (
        area in {"main_boa", "class_x"} and status == "passed" and community_publishable(type_key)
    )


async def approve(
    sessions,
    transition_id,
    *,
    actor_id,
    roles,
    guild_id,
    channel_id,
    message_id,
    community_guild_id,
    community_channel_id,
    ping=None,
):
    if not is_class_x(roles):
        raise PermissionError(
            "Only Class-X Overwatch members or holders of The Administrator role may approve community publication"
        )
    if community_guild_id <= 0 or community_channel_id <= 0 or community_guild_id == guild_id:
        raise ValueError("Configure a separate community server and destination channel")
    async with sessions.begin() as session:
        job = await session.get(Transition, transition_id)
        if job is None:
            raise ValueError("Storage record is unavailable")
        proposal = await session.scalar(
            select(Proposal).where(Proposal.id == job.proposal_id).with_for_update()
        )
        if (
            proposal.guild_id != guild_id
            or job.storage_channel_id != channel_id
            or job.storage_message_id != message_id
        ):
            raise PermissionError(
                "Publish must be used on the final storage message in the original server"
            )
        if (
            job.storage_state != "posted"
            or proposal.area != job.area
            or not final_publishable(proposal.area, proposal.status, proposal.proposal_type)
            or job.snapshot["status"] != "passed"
            or job.snapshot["proposal_type"] != proposal.proposal_type
        ):
            raise PermissionError(
                "Only final passed, publishable proposals can be sent to the community"
            )
        existing = await session.scalar(
            select(PublicationRequest).where(
                PublicationRequest.proposal_id == proposal.id,
                PublicationRequest.proposal_version == proposal.version,
            )
        )
        if existing:
            return existing
        snapshot = dict(job.snapshot)
        snapshot.update(
            ping=ping or {"roles": [], "users": [], "everyone": False},
            proposal_version=proposal.version,
            community_guild_id=community_guild_id,
            community_channel_id=community_channel_id,
        )
        request = PublicationRequest(
            proposal_id=proposal.id,
            proposal_version=proposal.version,
            transition_id=job.id,
            approved_by=actor_id,
            snapshot=snapshot,
            community_guild_id=community_guild_id,
            community_channel_id=community_channel_id,
        )
        session.add(request)
        session.add(
            AuditEvent(
                actor_id=actor_id, proposal_id=proposal.id, action="community_publication_approved"
            )
        )
    return request


def canonical_snapshot(request):
    content = json.dumps(
        request.snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return content, hashlib.sha256(content.encode("utf-8")).hexdigest()


async def ensure_ledger(ledger_sessions, request):
    content, digest = canonical_snapshot(request)
    if not final_publishable(
        request.snapshot["area"], request.snapshot["status"], request.snapshot["proposal_type"]
    ):
        raise PermissionError("Ledger refuses publication of a restricted or non-final proposal")
    async with ledger_sessions.begin() as session:
        await session.execute(
            insert(Publication)
            .values(
                id=request.id,
                proposal_id=request.proposal_id,
                proposal_version=request.proposal_version,
                guild_id=request.snapshot["guild_id"],
                approved_by=request.approved_by,
                content=content,
                content_sha256=digest,
            )
            .on_conflict_do_nothing(index_elements=["proposal_id", "proposal_version"])
        )
        record = await session.scalar(
            select(Publication).where(
                Publication.proposal_id == request.proposal_id,
                Publication.proposal_version == request.proposal_version,
            )
        )
        if (
            record.id != request.id
            or record.content_sha256 != digest
            or record.content != content
            or record.approved_by != request.approved_by
        ):
            raise ValueError("Publication ledger mismatch; delivery needs review")
        await session.execute(
            insert(PublicationDelivery)
            .values(
                publication_id=request.id,
                community_guild_id=request.community_guild_id,
                community_channel_id=request.community_channel_id,
            )
            .on_conflict_do_nothing(index_elements=["publication_id"])
        )
        receipt = await session.get(PublicationDelivery, request.id)
        if (
            receipt.community_guild_id != request.community_guild_id
            or receipt.community_channel_id != request.community_channel_id
        ):
            raise ValueError("Ledger destination mismatch; delivery needs review")


async def process_publication(primary_sessions, ledger_sessions, request_id, *, preflight, send):
    async with primary_sessions() as session:
        request = await session.get(PublicationRequest, request_id)
    await ensure_ledger(ledger_sessions, request)
    async with ledger_sessions() as session:
        receipt = await session.get(PublicationDelivery, request_id)
    if receipt.state == "pending":
        async with primary_sessions() as session:
            proposal = await session.get(Proposal, request.proposal_id)
            if (
                proposal is None
                or proposal.version != request.proposal_version
                or proposal.area != request.snapshot["area"]
                or not final_publishable(proposal.area, proposal.status, proposal.proposal_type)
            ):
                raise PermissionError("Proposal is no longer eligible for the approved publication")
        await preflight(request)
        async with ledger_sessions.begin() as session:
            claim = await session.scalar(
                update(PublicationDelivery)
                .where(
                    PublicationDelivery.publication_id == request_id,
                    PublicationDelivery.state == "pending",
                )
                .values(state="sending")
                .returning(PublicationDelivery.publication_id)
            )
        if claim:
            try:
                message_id = await send(request)
            except Exception:  # noqa: BLE001 -- preserve ambiguous external outcomes
                async with ledger_sessions.begin() as session:
                    receipt = await session.get(PublicationDelivery, request_id)
                    receipt.state = "uncertain"
            else:
                async with ledger_sessions.begin() as session:
                    receipt = await session.get(PublicationDelivery, request_id)
                    receipt.state, receipt.message_id = "published", message_id
    async with ledger_sessions() as session:
        receipt = await session.get(PublicationDelivery, request_id)
    async with primary_sessions.begin() as session:
        request = await session.get(PublicationRequest, request_id)
        previous = request.state
        request.state, request.message_id = receipt.state, receipt.message_id
        if previous != receipt.state:
            session.add(
                AuditEvent(
                    actor_id=request.approved_by,
                    proposal_id=request.proposal_id,
                    action="community_delivery_" + receipt.state,
                )
            )
    return receipt
