"""One-time local reset; run with bot stopped. Ledger/community are never mutated."""

import argparse
import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import discord
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import create_async_engine

from tanos.config import Settings, load_areas
from tanos.models import PrimaryBase


async def reset(execute=False):
    settings = Settings.from_env()
    areas = load_areas(settings.areas_path)
    engine = create_async_engine(settings.primary_url)
    client = discord.Client(intents=discord.Intents.none())
    try:
        await client.login(settings.token)
        async with engine.connect() as connection:
            snapshot = {
                table.name: [
                    dict(row) for row in (await connection.execute(select(table))).mappings()
                ]
                for table in PrimaryBase.metadata.sorted_tables
            }
        if any(row["guild_id"] != settings.guild_id for row in snapshot["proposals"]):
            raise ValueError("Reset refused: database contains another server's proposals")
        channels = {
            group[k] for group in areas["channel_groups"].values() for k in ("passed", "failed")
        }
        tracked = set()
        for row in snapshot["proposal_posts"]:
            if row["message_id"]:
                tracked.add((row["channel_id"], row["message_id"]))
        for row in snapshot["transitions"]:
            for prefix in ("source", "storage", "next"):
                if row.get(prefix + "_message_id"):
                    tracked.add((row[prefix + "_channel_id"], row[prefix + "_message_id"]))
        messages = {}
        for channel_id in channels | {c for c, _ in tracked}:
            channel = await client.fetch_channel(channel_id)
            if (
                not isinstance(channel, discord.TextChannel)
                or channel.guild.id != settings.guild_id
            ):
                raise ValueError("Reset channel outside configured server")
            if channel_id in channels:
                async for message in channel.history(limit=None):
                    header = message.embeds[0].author.name if message.embeds else ""
                    if message.author.id == client.user.id and re.fullmatch(
                        r"(?:RANK(?: PROPOSAL)?|MOTION|LAW|SECRET|PRIVATE|RECOMMENDATION)-\d+",
                        header or "",
                    ):
                        messages[(channel_id, message.id)] = message
            for c, message_id in tracked:
                if c == channel_id and (c, message_id) not in messages:
                    try:
                        message = await channel.fetch_message(message_id)
                    except discord.NotFound:
                        continue
                    if message.author.id != client.user.id:
                        raise ValueError("Tracked message is not owned by this bot")
                    messages[(c, message_id)] = message
        print(
            json.dumps(
                {
                    "proposal_records": len(snapshot["proposals"]),
                    "messages_to_delete": len(messages),
                    "execute": execute,
                }
            )
        )
        if not execute:
            return
        directory = Path("backups") / datetime.now(UTC).strftime("reset-%Y%m%d-%H%M%S")
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "primary.json").write_text(
            json.dumps(snapshot, default=str, indent=2), encoding="utf-8"
        )
        (directory / "messages.json").write_text(
            json.dumps(
                [
                    {
                        "channel_id": c,
                        "message_id": m,
                        "content": message.content,
                        "embeds": [e.to_dict() for e in message.embeds],
                    }
                    for (c, m), message in messages.items()
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
        for message in messages.values():
            try:
                await message.delete()
            except discord.NotFound:
                pass
        async with engine.begin() as connection:
            for table in reversed(PrimaryBase.metadata.sorted_tables):
                await connection.execute(delete(table))
        print(
            json.dumps({"reset_complete": True, "backup": str(directory), "ledger_preserved": True})
        )
    finally:
        await client.close()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    asyncio.run(reset(parser.parse_args().execute))
