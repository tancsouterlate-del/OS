"""Durable inactivity requests; acceptance writes are retried before notification."""
from datetime import datetime, date
from zoneinfo import ZoneInfo
import uuid
import re
from sqlalchemy import BigInteger, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column
from quota.store import Base, now

def today():
    return datetime.now(ZoneInfo('America/Chicago')).date()

def end_date(text):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",text.strip()):
        raise ValueError("Use YYYY-MM-DD for the end date")
    value=date.fromisoformat(text.strip())
    if value < today():
        raise ValueError('End date cannot be in the past')
    return value.isoformat()

class INRequest(Base):
    __tablename__='tanos_in_request'
    id: Mapped[str]=mapped_column(String(36),primary_key=True)
    discord_id: Mapped[int]=mapped_column(BigInteger)
    person_id: Mapped[int]=mapped_column(BigInteger)
    username: Mapped[str]=mapped_column(String(30))
    until: Mapped[str]=mapped_column(String(10))
    reason: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(20),default='pending')
    message_id: Mapped[int]=mapped_column(BigInteger,default=0)
    channel_id: Mapped[int]=mapped_column(BigInteger)
    reviewer: Mapped[int]=mapped_column(BigInteger,default=0)
    created: Mapped[str]=mapped_column(String(40))
    notified: Mapped[int]=mapped_column(Integer,default=0)
    cleaned: Mapped[int]=mapped_column(Integer,default=0)

class Requests:
    def __init__(self,db):self.db=db
    async def cache(self):
        if self.db.in_cache is None:
            async with self.db.sessions() as s:
                self.db.in_cache={r.id:r for r in (await s.scalars(select(INRequest))).all()}
        return self.db.in_cache
    async def all(self):
        return list((await self.cache()).values())
    async def create(self,discord_id,uid,name,until,reason,channel_id):
        until=end_date(until)
        cache=await self.cache()
        async with self.db.lock:
            if any(r.status in ('pending','accepting') and (r.discord_id==discord_id or r.person_id==uid) for r in cache.values()):
                raise ValueError('There is already a pending request for this user or Roblox account')
            item=INRequest(id=str(uuid.uuid4()),discord_id=discord_id,person_id=uid,username=name,
                until=until,reason=reason,status='pending',message_id=0,channel_id=channel_id,
                reviewer=0,created=now(),notified=0,cleaned=0)
            async with self.db.sessions.begin() as s:
                s.add(item)
            cache[item.id]=item
            return item
    async def update(self,rid,**values):
        cache=await self.cache()
        async with self.db.lock:
            async with self.db.sessions.begin() as s:
                item=await s.get(INRequest,rid)
                for key,value in values.items():setattr(item,key,value)
            cache[rid]=item
    async def decide(self,rid,actor,accept):
        cache=await self.cache()
        async with self.db.lock:
            current=cache.get(rid)
            if not current or current.status!='pending':return False
            if accept:end_date(current.until)
            async with self.db.sessions.begin() as s:
                item=await s.get(INRequest,rid)
                item.status='accepting' if accept else 'declined'
                item.reviewer=actor
            cache[rid]=item
            return True
    async def exempt_ids(self):
        return {r.person_id for r in await self.all() if r.status=='accepted' and date.fromisoformat(r.until)>=today()}
