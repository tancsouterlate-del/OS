from datetime import UTC, datetime

from sqlalchemy import select

from tanos.config import AREA_ROLES
from tanos.models import AuditEvent, Ballot, Proposal, ProposalPost, Vote
from tanos.policy import is_class_x, permissions


class StaleRosterError(RuntimeError):
    pass


def required_voters(area, roster):
    return {
        user_id
        for user_id, roles in roster.items()
        if permissions(area, roles, AREA_ROLES[area]).vote
    }


async def apply_ballot(
    sessions,
    proposal_id,
    guild_id,
    roster,
    *,
    actor_id,
    choice=None,
    channel_id=None,
    message_id=None,
    roster_current=lambda: True,
    test_single_approval=False,
):
    """Serialize vote and closure on the proposal row; never call Discord in this transaction."""
    if choice is not None and choice not in {"yes", "no", "veto"}:
        raise ValueError("Choose Approve or Reject")
    async with sessions.begin() as session:
        proposal = await session.scalar(
            select(Proposal).where(Proposal.id == proposal_id).with_for_update()
        )
        if proposal is None or proposal.guild_id != guild_id:
            raise PermissionError("Proposal does not belong to this server")
        receipt = await session.get(ProposalPost, proposal_id)
        if receipt is None or receipt.state != "posted":
            raise ValueError("Proposal delivery must be confirmed before voting")
        if choice is not None and (
            receipt.channel_id != channel_id or receipt.message_id != message_id
        ):
            raise PermissionError("Voting buttons must be used on the original proposal message")
        if proposal.status != "submitted":
            if choice is not None:
                raise ValueError("Voting is closed for this proposal")
            return await session.get(Ballot, proposal_id)
        if not roster_current():
            raise StaleRosterError("Membership changed while checking; try voting again")
        required = required_voters(proposal.area, roster)
        stage = "main_boa" if proposal.area == "main_boa" else "initial"
        if choice == "veto" and not is_class_x(roster.get(actor_id, set())):
            raise PermissionError(
                "Only Class-X Overwatch members or holders of The Administrator role can veto"
            )
        if choice is not None and choice != "veto":
            if actor_id not in required:
                raise PermissionError("Your current roles do not permit voting on this proposal")
            vote = await session.scalar(
                select(Vote).where(
                    Vote.proposal_id == proposal_id, Vote.stage == stage, Vote.voter_id == actor_id
                )
            )
            if vote is None:
                session.add(
                    Vote(proposal_id=proposal_id, stage=stage, voter_id=actor_id, choice=choice)
                )
                action = "vote_cast_" + choice
            elif vote.choice != choice:
                vote.choice = choice
                action = "vote_changed_" + choice
            else:
                action = None
            if action:
                session.add(AuditEvent(actor_id=actor_id, proposal_id=proposal_id, action=action))
        await session.flush()
        votes = (
            await session.scalars(
                select(Vote).where(Vote.proposal_id == proposal_id, Vote.stage == stage)
            )
        ).all()
        counted = {
            v.voter_id: v.choice
            for v in votes
            if v.voter_id in required and v.choice in {"yes", "no"}
        }
        approve = sum(c == "yes" for c in counted.values())
        reject = sum(c == "no" for c in counted.values())
        ballot = await session.get(Ballot, proposal_id)
        if ballot is None:
            ballot = Ballot(proposal_id=proposal_id, version=0, displayed_version=0)
            session.add(ballot)
        before = (ballot.required_ids, ballot.approve_count, ballot.reject_count)
        after = (sorted(required), approve, reject)
        ballot.required_ids, ballot.approve_count, ballot.reject_count = after
        ballot.checked_at = datetime.now(UTC)
        if before != after:
            ballot.version += 1
        # An empty electorate is not sufficient to close a proposal.
        test_pass = test_single_approval and approve >= 1
        if choice == "veto":
            proposal.status = "vetoed"
            proposal.version += 1
            ballot.closed_at = datetime.now(UTC)
            ballot.version += 1
            session.add(
                AuditEvent(actor_id=actor_id, proposal_id=proposal_id, action="class_x_veto")
            )
        elif required and (test_pass or required.issubset(counted)):
            proposal.status = "passed" if test_pass or approve > reject else "failed"
            proposal.version += 1
            ballot.closed_at = datetime.now(UTC)
            ballot.version += 1
            session.add(
                AuditEvent(
                    actor_id=actor_id,
                    proposal_id=proposal_id,
                    action=("test_ballot_closed_" if test_pass else "ballot_closed_")
                    + proposal.status,
                )
            )
        await session.flush()
        if not roster_current():
            raise StaleRosterError("Membership changed while checking; try voting again")
    return ballot
