from sqlalchemy import select, update

from tanos.models import AuditEvent, Ballot, Proposal, ProposalPost, Transition


def needs_main_boa(area, result, type_key):
    return area not in {"main_boa", "class_x"} and result == "passed" and type_key != "secret"


async def plan_transition(sessions, proposal_id, areas, actor_id=None):
    async with sessions.begin() as session:
        proposal = await session.scalar(
            select(Proposal).where(Proposal.id == proposal_id).with_for_update()
        )
        if proposal is None or proposal.status not in {"passed", "failed", "vetoed"}:
            return None
        existing = await session.scalar(
            select(Transition).where(
                Transition.proposal_id == proposal_id, Transition.area == proposal.area
            )
        )
        if existing:
            return existing
        ballot = await session.get(Ballot, proposal_id)
        source = await session.get(ProposalPost, proposal_id)
        if ballot is None or not ballot.closed_at or source is None or source.state != "posted":
            return None
        group = areas["areas"][proposal.area]["channel_group"]
        storage = areas["channel_groups"][group]["failed" if proposal.status == "vetoed" else proposal.status]
        next_channel = None
        if needs_main_boa(proposal.area, proposal.status, proposal.proposal_type):
            next_group = areas["areas"]["main_boa"]["channel_group"]
            next_channel = areas["channel_groups"][next_group]["proposals"]
        targets = [source.channel_id, storage] + ([next_channel] if next_channel else [])
        if len(targets) != len(set(targets)):
            raise ValueError(
                "Transition destinations must be distinct from each other and the original"
            )
        snapshot = {
            key: getattr(proposal, key)
            for key in (
                "guild_id",
                "area",
                "origin_area",
                "author_id",
                "title",
                "body",
                "proposal_type",
                "motion_number",
                "attachment_links",
                "status",
            )
        }
        snapshot.update(
            created_at=proposal.created_at.isoformat(),
            approve_count=ballot.approve_count,
            reject_count=ballot.reject_count,
            required_ids=ballot.required_ids,
            closed_at=ballot.closed_at.isoformat(),
        )
        job = Transition(
            proposal_id=proposal_id,
            area=proposal.area,
            snapshot=snapshot,
            source_channel_id=source.channel_id,
            source_message_id=source.message_id,
            storage_channel_id=storage,
            next_channel_id=next_channel,
            next_state="pending" if next_channel else "skipped",
        )
        session.add(job)
        session.add(
            AuditEvent(
                actor_id=actor_id or proposal.author_id,
                proposal_id=proposal_id,
                action="transition_planned_" + proposal.area,
            )
        )
    return job


async def get_job(sessions, job_id):
    async with sessions() as session:
        return await session.get(Transition, job_id)


async def send_step(sessions, job_id, step, send, actor_id=None):
    state_field = getattr(Transition, step + "_state")
    async with sessions.begin() as session:
        claimed = await session.scalar(
            update(Transition)
            .where(Transition.id == job_id, state_field == "pending")
            .values({step + "_state": "sending"})
            .returning(Transition.id)
        )
    if not claimed:
        return
    job = await get_job(sessions, job_id)
    try:
        message_id = await send(job)
    except Exception:  # noqa: BLE001 -- a send failure may already have created a message
        async with sessions.begin() as session:
            job = await session.get(Transition, job_id)
            setattr(job, step + "_state", "uncertain")
            session.add(
                AuditEvent(
                    actor_id=actor_id or job.snapshot["author_id"],
                    proposal_id=job.proposal_id,
                    action="transition_" + step + "_uncertain",
                )
            )
        return
    async with sessions.begin() as session:
        job = await session.get(Transition, job_id)
        setattr(job, step + "_message_id", message_id)
        setattr(job, step + "_state", "posted")
        session.add(
            AuditEvent(
                actor_id=actor_id or job.snapshot["author_id"],
                proposal_id=job.proposal_id,
                action="transition_" + step + "_confirmed",
            )
        )


async def activate(sessions, job_id, actor_id=None):
    async with sessions.begin() as session:
        job = await session.get(Transition, job_id)
        proposal = await session.scalar(
            select(Proposal).where(Proposal.id == job.proposal_id).with_for_update()
        )
        if (
            job.activated
            or job.storage_state != "posted"
            or job.next_state not in {"posted", "skipped"}
        ):
            return
        if proposal.area != job.area or proposal.status != job.snapshot["status"]:
            raise ValueError("Proposal stage changed; transition needs review")
        if job.next_state == "posted":
            proposal.origin_area = proposal.origin_area or proposal.area
            proposal.area, proposal.status = "main_boa", "submitted"
            proposal.version += 1
            receipt = await session.get(ProposalPost, proposal.id)
            receipt.channel_id, receipt.message_id = job.next_channel_id, job.next_message_id
            ballot = await session.get(Ballot, proposal.id)
            ballot.required_ids, ballot.approve_count, ballot.reject_count = [], 0, 0
            ballot.closed_at = None
            ballot.version += 1
            ballot.displayed_version = 0
            session.add(
                AuditEvent(
                    actor_id=actor_id or proposal.author_id,
                    proposal_id=proposal.id,
                    action="stage_opened_main_boa",
                )
            )
        job.activated = True


async def process_transition(
    sessions, job_id, *, preflight, send_storage, send_next, delete_original, actor_id=None
):
    job = await get_job(sessions, job_id)
    if job.deleted:
        return job
    await preflight(job)
    await send_step(sessions, job_id, "storage", send_storage, actor_id)
    job = await get_job(sessions, job_id)
    if job.storage_state != "posted":
        return job
    if job.next_state != "skipped":
        await send_step(sessions, job_id, "next", send_next, actor_id)
    await activate(sessions, job_id, actor_id)
    job = await get_job(sessions, job_id)
    if not job.activated or job.next_state not in {"posted", "skipped"}:
        return job
    # Deletion by fixed message ID is idempotent; its callback treats NotFound as success.
    await delete_original(job)
    async with sessions.begin() as session:
        job = await session.get(Transition, job_id)
        job.deleted = True
        receipt = await session.get(ProposalPost, job.proposal_id)
        if (
            receipt.message_id == job.source_message_id
            and receipt.channel_id == job.source_channel_id
        ):
            ballot = await session.get(Ballot, job.proposal_id)
            if ballot:
                ballot.displayed_version = ballot.version
        session.add(
            AuditEvent(
                actor_id=actor_id or job.snapshot["author_id"],
                proposal_id=job.proposal_id,
                action="transition_original_deleted",
            )
        )
    return job
