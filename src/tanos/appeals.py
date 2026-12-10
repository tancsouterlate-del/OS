"""Durable appeal submission and first-decision-wins storage."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from tanos.models import AppealCounter, AppealDraft, BanAppeal


class AppealStore:
    def __init__(self, sessions):
        self.sessions = sessions

    async def draft(self, applicant_id):
        async with self.sessions() as session:
            return await session.get(AppealDraft, applicant_id)

    async def begin_draft(self, applicant_id, kind, snapshot, channel_id):
        if kind not in {"game", "discord"}:
            raise ValueError("Choose Game Ban or Discord Ban.")
        async with self.sessions.begin() as session:
            pending = await session.scalar(
                select(BanAppeal.id).where(BanAppeal.open_key == f"{kind}:{applicant_id}")
            )
            if pending:
                raise ValueError("You already have a pending appeal of this type.")
            existing = await session.get(AppealDraft, applicant_id)
            if existing:
                if existing.kind != kind:
                    raise ValueError(
                        "You already have an appeal in progress. Reply cancel before starting a different appeal."
                    )
                return existing
            row = AppealDraft(
                applicant_id=applicant_id,
                kind=kind,
                stage="ban_reason",
                snapshot=snapshot,
                dm_channel_id=channel_id,
            )
            session.add(row)
        return row

    async def set_prompt(self, applicant_id, message_id):
        async with self.sessions.begin() as session:
            await session.execute(
                update(AppealDraft)
                .where(AppealDraft.applicant_id == applicant_id)
                .values(prompt_message_id=message_id)
            )

    async def cancel_draft(self, applicant_id):
        async with self.sessions.begin() as session:
            draft = await session.get(AppealDraft, applicant_id)
            if draft:
                await session.delete(draft)

    async def answer(self, applicant_id, message_id, text, review_channels):
        if not 1 <= len(text) <= 1000:
            raise ValueError("Send a text answer of 1–1,000 characters.")
        try:
            async with self.sessions.begin() as session:
                row = await session.scalar(
                    select(AppealDraft)
                    .where(AppealDraft.applicant_id == applicant_id)
                    .with_for_update()
                )
                if row is None or message_id <= max(
                    row.last_message_id, row.prompt_message_id or 0
                ):
                    return None
                if row.stage == "ban_reason":
                    row.snapshot = {**row.snapshot, "ban_reason": text}
                    row.stage = "appeal"
                    row.last_message_id = message_id
                    row.prompt_message_id = None
                    return None
                if row.stage != "appeal":
                    raise ValueError("This appeal cannot accept an answer right now.")
                result = BanAppeal(
                    id=uuid.uuid4(),
                    applicant_id=applicant_id,
                    kind=row.kind,
                    state="pending",
                    open_key=f"{row.kind}:{applicant_id}",
                    snapshot={**row.snapshot, "appeal": text},
                    review_channel_id=review_channels[row.kind],
                )
                session.add(result)
                await session.delete(row)
            return result
        except IntegrityError as error:
            raise ValueError("You already have a pending appeal of this type.") from error

    async def submit(self, applicant_id, kind, snapshot, review_channel_id):
        if kind not in {"game", "discord"}:
            raise ValueError("Choose a game or Discord ban appeal.")
        row = BanAppeal(
            id=uuid.uuid4(),
            applicant_id=applicant_id,
            kind=kind,
            state="pending",
            open_key=f"{kind}:{applicant_id}",
            snapshot=snapshot,
            review_channel_id=review_channel_id,
        )
        try:
            async with self.sessions.begin() as session:
                session.add(row)
        except IntegrityError as error:
            raise ValueError("You already have a pending appeal of this type.") from error
        return row

    async def get(self, identifier):
        async with self.sessions() as session:
            return await session.get(BanAppeal, identifier)

    async def decide(self, identifier, reviewer_id, approved, reason=None):
        row = await self.get(identifier)
        if row is None:
            raise ValueError("Appeal not found.")
        if reviewer_id == row.applicant_id:
            raise ValueError("You cannot review your own appeal.")
        if not approved and (not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000):
            raise ValueError("Provide a decision reason of 1–1,000 characters.")
        async with self.sessions.begin() as session:
            result = await session.execute(
                update(BanAppeal)
                .where(BanAppeal.id == identifier, BanAppeal.state == "pending")
                .values(
                    state="approved" if approved else "denied",
                    open_key=None,
                    reviewer_id=reviewer_id,
                    decision_reason=None if approved else reason.strip(),
                    decided_at=datetime.now(UTC),
                )
            )
            if result.rowcount != 1:
                raise ValueError("This appeal has already been reviewed.")
        return await self.get(identifier)

    async def pending(self):
        async with self.sessions() as session:
            return list(
                (await session.scalars(select(BanAppeal).where(BanAppeal.state == "pending"))).all()
            )

    async def work(self):
        async with self.sessions() as session:
            return list(
                (
                    await session.scalars(
                        select(BanAppeal).where(
                            or_(
                                BanAppeal.delivered.is_(False),
                                and_(
                                    BanAppeal.receipts["ticket_channel_id"]
                                    .as_string()
                                    .is_not(None),
                                    BanAppeal.receipts["ticket_deleted"].as_boolean().is_not(True),
                                ),
                            )
                        )
                    )
                ).all()
            )

    async def for_user(self, applicant_id):
        async with self.sessions() as session:
            return list(
                (
                    await session.scalars(
                        select(BanAppeal)
                        .where(BanAppeal.applicant_id == applicant_id)
                        .order_by(BanAppeal.created_at.desc())
                        .limit(5)
                    )
                ).all()
            )

    async def patch(self, identifier, receipts=None, **fields):
        async with self.sessions.begin() as session:
            row = await session.scalar(
                select(BanAppeal).where(BanAppeal.id == identifier).with_for_update()
            )
            if receipts:
                row.receipts = {**row.receipts, **receipts}
            for key, value in fields.items():
                setattr(row, key, value)

    async def reserve_ticket(self, identifier):
        async with self.sessions.begin() as session:
            row = await session.scalar(
                select(BanAppeal).where(BanAppeal.id == identifier).with_for_update()
            )
            if row.state != "pending":
                raise ValueError("This appeal has already been reviewed.")
            if row.receipts.get("ticket_number"):
                return row.receipts["ticket_number"]
            insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
            await session.execute(
                insert(AppealCounter)
                .values(kind=row.kind, value=0)
                .on_conflict_do_nothing(index_elements=["kind"])
            )
            number = await session.scalar(
                update(AppealCounter)
                .where(AppealCounter.kind == row.kind)
                .values(value=AppealCounter.value + 1)
                .returning(AppealCounter.value)
            )
            row.receipts = {**row.receipts, "ticket_number": number}
            return number
