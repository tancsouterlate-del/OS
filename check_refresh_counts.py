"""Read-only, content-free diagnostic for archived display retries."""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tanos.config import Settings
from tanos.models import Ballot, Proposal, Transition


async def check():
    settings = Settings.from_env(require_token=False)
    engine = create_async_engine(settings.primary_url)
    try:
        async with async_sessionmaker(engine)() as session:
            rows = (
                await session.execute(
                    select(Ballot.version, Ballot.displayed_version, Transition.deleted)
                    .select_from(Proposal)
                    .join(Ballot, Ballot.proposal_id == Proposal.id)
                    .join(
                        Transition,
                        (Transition.proposal_id == Proposal.id)
                        & (Transition.area == Proposal.area),
                    )
                )
            ).all()
            print(
                {
                    "completed_deleted": sum(bool(row.deleted) for row in rows),
                    "deleted_still_dirty": sum(
                        bool(row.deleted) and row.version != row.displayed_version for row in rows
                    ),
                }
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(check())
