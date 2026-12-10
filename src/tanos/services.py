from tanos.config import AREA_ROLES
from tanos.models import AuditEvent, Proposal
from tanos.policy import permissions


async def create_draft(
    sessions, *, guild_id: int, actor_id: int, roles: set[int], area: str, title: str, body: str
):
    """Internal foundation only. Caller must obtain fresh roles from Discord."""
    if area not in AREA_ROLES:
        raise ValueError("Unknown area")
    if area == "main_boa":
        raise NotImplementedError("Main BoA submission routing is not settled here")
    if not permissions(area, roles, AREA_ROLES[area]).propose:
        raise PermissionError("Role does not permit proposals in this area")
    title, body = title.strip(), body.strip()
    if not 1 <= len(title) <= 200 or not 1 <= len(body) <= 4000:
        raise ValueError("Title must be 1–200 and body 1–4000 characters")
    async with sessions.begin() as session:
        proposal = Proposal(
            guild_id=guild_id, author_id=actor_id, area=area, title=title, body=body
        )
        session.add(proposal)
        await session.flush()
        session.add(AuditEvent(actor_id=actor_id, proposal_id=proposal.id, action="draft_created"))
    return proposal.id
