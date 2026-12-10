"""Transactional ledger. PostgreSQL in production, SQLite for local tests."""
import asyncio
import os
from datetime import datetime, timezone
from sqlalchemy import BigInteger, Integer, String, Text, select, delete
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

class Base(DeclarativeBase):
    pass

class State(Base):
    __tablename__ = 'tanos_quota_state'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    period: Mapped[int] = mapped_column(Integer, default=1)
    started: Mapped[str] = mapped_column(String(40))
    initialized: Mapped[int] = mapped_column(Integer, default=0)
    shift_cursor: Mapped[int] = mapped_column(BigInteger, default=0)
    event_cursor: Mapped[int] = mapped_column(BigInteger, default=0)

class Person(Base):
    __tablename__ = 'tanos_quota_person'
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
    __tablename__ = 'tanos_quota_log'
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    person_id: Mapped[int] = mapped_column(BigInteger)
    period: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))
    amount: Mapped[int] = mapped_column(BigInteger)
    approver: Mapped[int] = mapped_column(BigInteger, default=0)
    source: Mapped[str] = mapped_column(Text, default='')

class Archive(Base):
    __tablename__ = 'tanos_quota_archive'
    period: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    weekly: Mapped[int] = mapped_column(BigInteger)
    points_half: Mapped[int] = mapped_column(Integer)
    categories: Mapped[str] = mapped_column(String(200))
    reset_by: Mapped[int] = mapped_column(BigInteger)
    closed: Mapped[str] = mapped_column(String(40))

class Discharge(Base):
    __tablename__ = 'tanos_quota_discharge'
    person_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String(30))
    actor: Mapped[int] = mapped_column(BigInteger)
    created: Mapped[str] = mapped_column(String(40))
    finished: Mapped[int] = mapped_column(Integer, default=0)

def now():
    return datetime.now(timezone.utc).isoformat()

def points(p):
    return 2 * (p.orientation + p.trainings + p.onsite) + p.attempts

class Store:
    def __init__(self, url=None):
        if not url and (os.getenv('RAILWAY_ENVIRONMENT') or os.getenv('RAILWAY_ENVIRONMENT_ID')) and not os.getenv('DATABASE_URL'):
            raise ValueError('Railway requires DATABASE_URL for persistent quota records')
        url = url or os.getenv('DATABASE_URL') or 'sqlite+aiosqlite:///quota-local.db'
        if url.startswith(('postgres://', 'postgresql://')):
            url = 'postgresql+asyncpg://' + url.split('://', 1)[1]
        self.engine = create_async_engine(url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.lock = asyncio.Lock()
        self._state = None
        self._people = {}
        self._logged = set()
        self._discharges = {}
        self.in_cache = None

    async def open(self):
        # Alembic owns table creation; do not silently create production schemas.
        async with self.lock:
            async with self.sessions.begin() as s:
                st = await s.get(State, 1)
                if not st:
                    st = State(id=1, period=1, started=now(), initialized=0, shift_cursor=0, event_cursor=0)
                    s.add(st)
            async with self.sessions() as s:
                self._state = await s.get(State, 1)
                self._people = {p.id: p for p in (await s.scalars(select(Person))).all()}
                self._logged = set((await s.scalars(select(Log.message_id))).all())
                self._discharges = {d.person_id: d for d in (await s.scalars(select(Discharge))).all()}

    async def state(self):
        return self._state

    async def snapshot(self):
        return dict(self._people)

    def is_logged(self, mid):
        return mid in self._logged

    async def initialize(self, balances):
        async with self.lock:
            async with self.sessions.begin() as s:
                st = await s.scalar(select(State).where(State.id == 1).with_for_update())
                if st.initialized:
                    return
                added = [Person(id=uid, **data) for uid, data in balances.items()]
                s.add_all(added)
                st.initialized = 1
            self._state = st
            self._people.update({p.id: p for p in added})

    async def credit(self, mid, uid, username, kind, amount, source='', approver=0):
        if kind not in ('shift', 'orientation', 'trainings', 'onsite', 'attempts'):
            raise ValueError('Invalid credit category')
        async with self.lock:
            if not self._state.initialized:
                raise ValueError('Tracker has not imported its starting balances')
            if mid in self._logged or uid in self._discharges:
                return False
            async with self.sessions.begin() as s:
                if await s.get(Log, mid):
                    duplicate = True
                else:
                    duplicate = False
                    p = await s.get(Person, uid)
                    if not p:
                        p = Person(id=uid, username=username, weekly=0, lifetime=0,
                            orientation=0, trainings=0, onsite=0, attempts=0, lifetime_half=0)
                        s.add(p)
                    p.username = username
                    if kind == 'shift':
                        p.weekly += amount
                    else:
                        setattr(p, kind, getattr(p, kind) + amount)
                    s.add(Log(message_id=mid, person_id=uid, period=self._state.period, kind=kind,
                        amount=amount, source=source, approver=approver))
            self._logged.add(mid)
            if duplicate:
                return False
            self._people[uid] = p
            return True

    async def cursor(self, kind, mid):
        key = kind + '_cursor'
        async with self.lock:
            if mid <= getattr(self._state, key):
                return
            async with self.sessions.begin() as s:
                st = await s.scalar(select(State).where(State.id == 1).with_for_update())
                setattr(st, key, max(getattr(st, key), mid))
            self._state = st

    async def reset(self, expected_period, actor):
        async with self.lock:
            async with self.sessions.begin() as s:
                st = await s.scalar(select(State).where(State.id == 1).with_for_update())
                if st.period != expected_period:
                    return False
                people = (await s.scalars(select(Person))).all()
                for p in people:
                    half = points(p)
                    s.add(Archive(period=st.period, person_id=p.id, weekly=p.weekly,
                        points_half=half, categories=f'{p.orientation},{p.trainings},{p.onsite},{p.attempts}',
                        reset_by=actor, closed=now()))
                    p.lifetime += p.weekly
                    p.lifetime_half += half
                    p.weekly = p.orientation = p.trainings = p.onsite = p.attempts = 0
                st.period += 1
                st.started = now()
            self._state = st
            self._people = {p.id: p for p in people}
            return True

    async def discharged(self):
        return dict(self._discharges)

    async def discharge(self, uid, username, actor):
        async with self.lock:
            if uid in self._discharges:
                return False
            record = Discharge(person_id=uid, username=username, actor=actor, created=now(), finished=0)
            async with self.sessions.begin() as s:
                s.add(record)
            self._discharges[uid] = record
            return True

    async def finish_discharge(self, uid):
        async with self.lock:
            async with self.sessions.begin() as s:
                record = await s.get(Discharge, uid)
                record.finished = 1
            self._discharges[uid] = record
