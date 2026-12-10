from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


class Databases:
    def __init__(self, primary_url: str, ledger_url: str):
        self.primary = create_async_engine(primary_url, pool_pre_ping=True)
        self.ledger = create_async_engine(ledger_url, pool_pre_ping=True)
        self.primary_sessions = async_sessionmaker(self.primary, expire_on_commit=False)
        self.ledger_sessions = async_sessionmaker(self.ledger, expire_on_commit=False)

    async def check(self):
        for engine, expected in ((self.primary, "0017"), (self.ledger, "0017")):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
                revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
                if revision != expected:
                    raise RuntimeError("Run migrations for both databases before starting")

    async def close(self):
        await self.primary.dispose()
        await self.ledger.dispose()
