from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from tanos.config import AREA_ROLES
from tanos.models import AuditEvent, Proposal, ProposalCounter, ProposalPost
from tanos.policy import permissions
from tanos.proposal_input import attachment_links, normalize_type
from tanos.proposal_types import TYPES, typed_title


async def submit(
    sessions,
    *,
    request_id,
    guild_id,
    actor_id,
    roles,
    area,
    title,
    body,
    channel_id,
    proposal_type,
    links="",
):
    if area not in AREA_ROLES:
        raise ValueError("Unknown area")
    if area == "main_boa":
        raise ValueError("Direct Main BoA submission is not implemented")
    if not permissions(area, roles, AREA_ROLES[area]).propose:
        raise PermissionError("Your current roles do not permit proposals in this area")
    type_key = normalize_type(proposal_type)
    if type_key not in TYPES:
        raise ValueError("Choose Rank, Motion, Law, Secret, Private or Recommendation")
    title, body = typed_title(title, type_key), body.strip()
    if not 1 <= len(body) <= 4000:
        raise ValueError("Title must be 1–200 and body 1–4000 characters")
    link_values = attachment_links(links)
    try:
        async with sessions.begin() as session:
            await session.execute(
                insert(ProposalCounter)
                .values(name=type_key, value=0)
                .on_conflict_do_nothing(index_elements=["name"])
            )
            number = await session.scalar(
                update(ProposalCounter)
                .where(ProposalCounter.name == type_key)
                .values(value=ProposalCounter.value + 1)
                .returning(ProposalCounter.value)
            )
            proposal = Proposal(
                guild_id=guild_id,
                author_id=actor_id,
                area=area,
                origin_area=area,
                title=title,
                body=body,
                status="submitted",
                motion_number=number,
                proposal_type=type_key,
                role_ids=sorted(roles),
                attachment_links=link_values,
            )
            session.add(proposal)
            await session.flush()
            session.add(
                ProposalPost(proposal_id=proposal.id, request_id=request_id, channel_id=channel_id)
            )
            session.add(
                AuditEvent(actor_id=actor_id, proposal_id=proposal.id, action="proposal_submitted")
            )
        return proposal.id
    except IntegrityError:
        # Only a verified receipt for the same actor/server is an idempotent replay.
        async with sessions() as session:
            existing = await session.scalar(
                select(Proposal)
                .join(ProposalPost)
                .where(
                    ProposalPost.request_id == request_id,
                    Proposal.author_id == actor_id,
                    Proposal.guild_id == guild_id,
                )
            )
            if existing is None:
                raise
            return existing.id


async def deliver(sessions, proposal_id, send):
    """Claim before external IO. Crash after claim requires manual reconciliation."""
    async with sessions.begin() as session:
        claimed = await session.scalar(
            update(ProposalPost)
            .where(ProposalPost.proposal_id == proposal_id, ProposalPost.state == "pending")
            .values(state="sending")
            .returning(ProposalPost.proposal_id)
        )
        if claimed is None:
            return await session.get(ProposalPost, proposal_id)
        proposal = await session.get(Proposal, proposal_id)
        receipt = await session.get(ProposalPost, proposal_id)
    try:
        message_id = await send(proposal, receipt.channel_id)
    except Exception:  # noqa: BLE001 -- never automatically retry ambiguous external IO
        async with sessions.begin() as session:
            receipt = await session.get(ProposalPost, proposal_id)
            receipt.state = "uncertain"
            session.add(
                AuditEvent(
                    actor_id=proposal.author_id,
                    proposal_id=proposal_id,
                    action="proposal_delivery_uncertain",
                )
            )
        return receipt
    async with sessions.begin() as session:
        receipt = await session.get(ProposalPost, proposal_id)
        receipt.state, receipt.message_id = "posted", message_id
        session.add(
            AuditEvent(
                actor_id=proposal.author_id, proposal_id=proposal_id, action="proposal_posted"
            )
        )
    return receipt
