import asyncio
import os

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from quota.in_requests import INRequest
from tanos.models import LedgerBase, PrimaryBase

load_dotenv()
database = context.get_x_argument(as_dictionary=True).get("database")
if database not in {"primary", "ledger"}:
    raise ValueError("Specify -x database=primary or -x database=ledger")
metadata = [PrimaryBase.metadata, INRequest.metadata] if database == "primary" else LedgerBase.metadata
url = os.environ[f"{database.upper()}_DATABASE_URL"]


def configure(connection):
    context.configure(
        connection=connection,
        target_metadata=metadata,
        compare_type=True,
        version_table="alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = create_async_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(configure)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url=url, target_metadata=metadata, literal_binds=True, dialect_opts={"paramstyle": "named"}
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(online())
