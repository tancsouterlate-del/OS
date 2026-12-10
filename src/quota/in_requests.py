"""Durable inactivity requests; acceptance writes are retried before notification."""

import re
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import JSON, BigInteger, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from quota.store import Base, State, now


def today():
    return datetime.now(ZoneInfo("America/Chicago")).date()


def end_date(text):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text.strip()):
        raise ValueError("Use YYYY-MM-DD for the end date")
    value = date.fromisoformat(text.strip())
    if value < today():
        raise ValueError("End date cannot be in the past")
    return value.isoformat()


class INRequest(Base):
    __tablename__ = "tanos_in_request"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    discord_id: Mapped[int] = mapped_column(BigInteger)
    person_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str] = mapped_column(String(30))
    until: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    message_id: Mapped[int] = mapped_column(BigInteger, default=0)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    reviewer: Mapped[int] = mapped_column(BigInteger, default=0)
    created: Mapped[str] = mapped_column(String(40))
    notified: Mapped[int] = mapped_column(Integer, default=0)
    duty_message_id: Mapped[int] = mapped_column(BigInteger, default=0)
    cleaned: Mapped[int] = mapped_column(Integer, default=0)
    exempt_log_targets: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Requests:
    def __init__(self, db):
        self.db = db

    async def all(self):
        async with self.db.sessions() as s:
            return (await s.scalars(select(INRequest))).all()

    async def create(self, discord_id, uid, name, until, reason, channel_id):
        until = end_date(until)
        async with self.db.lock, self.db.sessions.begin() as s:
            await s.scalar(select(State).where(State.id == 1).with_for_update())
            active = await s.scalar(
                select(INRequest).where(
                    INRequest.status.in_(["pending", "accepting"]),
                    (INRequest.discord_id == discord_id) | (INRequest.person_id == uid),
                )
            )
            if active:
                raise ValueError(
                    "There is already a pending request for this user or Roblox account"
                )
            item = INRequest(
                id=str(uuid.uuid4()),
                discord_id=discord_id,
                person_id=uid,
                username=name,
                until=until,
                reason=reason,
                status="pending",
                message_id=0,
                channel_id=channel_id,
                reviewer=0,
                created=now(),
                notified=0,
                cleaned=0,
                duty_message_id=0,
            )
            s.add(item)
            return item

    async def update(self, rid, **values):
        async with self.db.lock, self.db.sessions.begin() as s:
            item = await s.get(INRequest, rid)
            for key, value in values.items():
                setattr(item, key, value)

    async def prepare_log_targets(self, rid, targets):
        async with self.db.lock, self.db.sessions.begin() as session:
            item = await session.scalar(
                select(INRequest).where(INRequest.id == rid).with_for_update()
            )
            if item is None or item.status != "accepting":
                raise ValueError("This IN request is not awaiting acceptance")
            if item.exempt_log_targets is None:
                item.exempt_log_targets = targets
            return dict(item.exempt_log_targets)

    async def decide(self, rid, actor, accept):
        async with self.db.lock, self.db.sessions.begin() as s:
            await s.scalar(select(State).where(State.id == 1).with_for_update())
            item = await s.get(INRequest, rid)
            if not item or item.status != "pending":
                return False
            if accept:
                end_date(item.until)
            item.status = "accepting" if accept else "declined"
            item.reviewer = actor
            return True

    async def exempt_ids(self):
        return {
            r.person_id
            for r in await self.all()
            if r.status == "accepted" and date.fromisoformat(r.until) >= today()
        }
