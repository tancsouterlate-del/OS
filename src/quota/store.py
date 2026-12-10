"""Transactional ledger. PostgreSQL in production, SQLite for local tests."""

import asyncio
import os
from datetime import UTC, datetime

from sqlalchemy import BigInteger, Integer, String, Text, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class State(Base):
    __tablename__ = "tanos_quota_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[int] = mapped_column(Integer, default=1)
    started: Mapped[str] = mapped_column(String(40))
    initialized: Mapped[int] = mapped_column(Integer, default=0)
    shift_cursor: Mapped[int] = mapped_column(BigInteger, default=0)
    event_cursor: Mapped[int] = mapped_column(BigInteger, default=0)


class Person(Base):
    __tablename__ = "tanos_quota_person"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String(30))
    weekly: Mapped[int] = mapped_column(BigInteger, default=0)
    lifetime: Mapped[int] = mapped_column(BigInteger, default=0)
    orientation: Mapped[int] = mapped_column(Integer, default=0)
    trainings: Mapped[int] = mapped_column(Integer, default=0)
    onsite: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lifetime_half: Mapped[int] = mapped_column(Integer, default=0)


class Log(Base):
    __tablename__ = "tanos_quota_log"
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    person_id: Mapped[int] = mapped_column(BigInteger)
    period: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))
    amount: Mapped[int] = mapped_column(BigInteger)
    approver: Mapped[int] = mapped_column(BigInteger, default=0)
    source: Mapped[str] = mapped_column(Text, default="")


class Archive(Base):
    __tablename__ = "tanos_quota_archive"
    period: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    weekly: Mapped[int] = mapped_column(BigInteger)
    points_half: Mapped[int] = mapped_column(Integer)
    categories: Mapped[str] = mapped_column(String(200))
    reset_by: Mapped[int] = mapped_column(BigInteger)
    closed: Mapped[str] = mapped_column(String(40))


class Discharge(Base):
    __tablename__ = "tanos_quota_discharge"
    person_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String(30))
    actor: Mapped[int] = mapped_column(BigInteger)
    created: Mapped[str] = mapped_column(String(40))
    finished: Mapped[int] = mapped_column(Integer, default=0)
    requires_exile: Mapped[int] = mapped_column(Integer, default=0)
    exile_state: Mapped[str] = mapped_column(String(20), default="not_requested")


def now():
    return datetime.now(UTC).isoformat()


def points(p):
    return 2 * (p.orientation + p.trainings + p.onsite) + p.attempts


class Store:
    def __init__(self, url=None):
        if (
            not url
            and (os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_ENVIRONMENT_ID"))
            and not os.getenv("DATABASE_URL")
        ):
            raise ValueError("Railway requires DATABASE_URL for persistent quota records")
        url = url or os.getenv("DATABASE_URL") or "sqlite+aiosqlite:///quota-local.db"
        if url.startswith(("postgres://", "postgresql://")):
            url = "postgresql+asyncpg://" + url.split("://", 1)[1]
        self.engine = create_async_engine(url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.lock = asyncio.Lock()

    async def open(self):
        # Alembic owns table creation; do not silently create production schemas.
        async with self.sessions() as s:
            if not await s.get(State, 1):
                s.add(
                    State(
                        id=1, period=1, started=now(), initialized=0, shift_cursor=0, event_cursor=0
                    )
                )
                await s.commit()

    async def state(self):
        async with self.sessions() as s:
            return await s.get(State, 1)

    async def snapshot(self):
        async with self.sessions() as s:
            return {p.id: p for p in (await s.scalars(select(Person))).all()}

    async def initialize(self, balances):
        async with self.lock, self.sessions.begin() as s:
            st = await s.scalar(select(State).where(State.id == 1).with_for_update())
            if st.initialized:
                return
            for uid, data in balances.items():
                s.add(Person(id=uid, **data))
            st.initialized = 1
            st.started = now()

    async def credit(self, mid, uid, username, kind, amount, source="", approver=0):
        async with self.lock, self.sessions.begin() as s:
            st = await s.scalar(select(State).where(State.id == 1).with_for_update())
            if not st.initialized:
                raise ValueError("Tracker has not imported its starting balances")
            if await s.get(Discharge, uid) or await s.get(Log, mid):
                return False
            p = await s.get(Person, uid)
            if not p:
                p = Person(
                    id=uid,
                    username=username,
                    weekly=0,
                    lifetime=0,
                    orientation=0,
                    trainings=0,
                    onsite=0,
                    attempts=0,
                    lifetime_half=0,
                )
                s.add(p)
            p.username = username
            if kind == "shift":
                p.weekly += amount
            elif kind in ("orientation", "trainings", "onsite", "attempts"):
                setattr(p, kind, getattr(p, kind) + amount)
            else:
                raise ValueError("Invalid credit category")
            s.add(
                Log(
                    message_id=mid,
                    person_id=uid,
                    period=st.period,
                    kind=kind,
                    amount=amount,
                    source=source,
                    approver=approver,
                )
            )
            return True

    async def cursor(self, kind, mid):
        async with self.lock, self.sessions.begin() as s:
            st = await s.scalar(select(State).where(State.id == 1).with_for_update())
            key = kind + "_cursor"
            setattr(st, key, max(getattr(st, key), mid))

    async def reset(self, expected_period, actor):
        async with self.lock, self.sessions.begin() as s:
            st = await s.scalar(select(State).where(State.id == 1).with_for_update())
            if st.period != expected_period:
                return False
            for p in (await s.scalars(select(Person))).all():
                half = points(p)
                s.add(
                    Archive(
                        period=st.period,
                        person_id=p.id,
                        weekly=p.weekly,
                        points_half=half,
                        categories=f"{p.orientation},{p.trainings},{p.onsite},{p.attempts}",
                        reset_by=actor,
                        closed=now(),
                    )
                )
                p.lifetime += p.weekly
                p.lifetime_half += half
                p.weekly = p.orientation = p.trainings = p.onsite = p.attempts = 0
            st.period += 1
            st.started = now()
            return True

    async def discharged(self):
        async with self.sessions() as s:
            return {d.person_id: d for d in (await s.scalars(select(Discharge))).all()}

    async def discharge(self, uid, username, actor, requires_exile=False):
        async with self.lock, self.sessions.begin() as s:
            await s.scalar(select(State).where(State.id == 1).with_for_update())
            if await s.get(Discharge, uid):
                return False
            s.add(
                Discharge(
                    person_id=uid,
                    username=username,
                    actor=actor,
                    created=now(),
                    finished=0,
                    requires_exile=int(requires_exile),
                    exile_state="pending" if requires_exile else "not_requested",
                )
            )
            return True

    async def set_exile_state(self, uid, state):
        async with self.lock, self.sessions.begin() as session:
            record = await session.get(Discharge, uid)
            record.exile_state = state

    async def finish_discharge(self, uid):
        async with self.lock, self.sessions.begin() as s:
            record = await s.get(Discharge, uid)
            record.finished = 1
