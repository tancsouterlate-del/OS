"""Resumable, rate-paced community history and trusted Dyno metadata indexing."""

import asyncio
import logging
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import aiohttp
import discord
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from tanos.background_checks import insert_for, utc
from tanos.dyno_records import dyno_records
from tanos.models import (
    CommunityHistoryCursor,
    DynoModerationRecord,
    MessageTrackingScope,
    ObservedMessage,
)

log = logging.getLogger(__name__)


async def ensure_cursor(sessions, guild_id, channel_id):
    async with sessions.begin() as session:
        await session.execute(
            insert_for(session, CommunityHistoryCursor)
            .values(
                guild_id=guild_id,
                channel_id=channel_id,
                before_id=0,
                latest_id=0,
                complete=False,
                error="",
            )
            .on_conflict_do_nothing(index_elements=["channel_id"])
        )
        return await session.get(CommunityHistoryCursor, channel_id)


async def save_mod_records(session, records):
    if records:
        await session.execute(
            insert_for(session, DynoModerationRecord)
            .values(records)
            .on_conflict_do_nothing(index_elements=["guild_id", "record_key", "kind"])
        )


async def index_history_page(sessions, guild_id, channel_id, messages, config):
    humans, records = [], []
    for message in messages:
        if (
            message.guild is None
            or message.guild.id != guild_id
            or message.channel.id != channel_id
        ):
            raise ValueError("History page is outside the configured community channel")
        if (
            not message.author.bot
            and not message.webhook_id
            and message.type in {discord.MessageType.default, discord.MessageType.reply}
        ):
            humans.append(
                {
                    "message_id": message.id,
                    "guild_id": guild_id,
                    "author_id": message.author.id,
                    "created_at": message.created_at,
                }
            )
        records.extend(dyno_records(message, config))
    async with sessions.begin() as session:
        cursor = await session.scalar(
            select(CommunityHistoryCursor)
            .where(CommunityHistoryCursor.channel_id == channel_id)
            .with_for_update()
        )
        if cursor is None or cursor.guild_id != guild_id:
            raise ValueError("History cursor was not initialized")
        if humans:
            await session.execute(
                insert_for(session, ObservedMessage)
                .values(humans)
                .on_conflict_do_nothing(index_elements=["message_id"])
            )
        await save_mod_records(session, records)
        if messages:
            cursor.latest_id = max(cursor.latest_id, max(message.id for message in messages))
            if not cursor.complete:
                cursor.before_id = min(message.id for message in messages)
        if not cursor.complete and len(messages) < 100:
            cursor.complete = True
        cursor.error = ""
        cursor.retry_at = (
            datetime.now(UTC) + timedelta(seconds=60)
            if cursor.complete and len(messages) < 100
            else None
        )
        return cursor.complete


async def history_summary(sessions, guild_id, log_channel_id, user_id):
    async with sessions() as session:
        scope = await session.get(MessageTrackingScope, guild_id)
        cursors = (
            await session.scalars(
                select(CommunityHistoryCursor).where(CommunityHistoryCursor.guild_id == guild_id)
            )
        ).all()
        complete = bool(
            scope
            and scope.inventory_complete
            and cursors
            and all(row.complete and not row.error for row in cursors)
        )
        source = next((row for row in cursors if row.channel_id == log_channel_id), None)
        moderation = None
        if source is not None and not source.error:
            counts = await session.execute(
                select(DynoModerationRecord.kind, func.count())
                .where(
                    DynoModerationRecord.guild_id == guild_id,
                    DynoModerationRecord.target_id == user_id,
                )
                .group_by(DynoModerationRecord.kind)
            )
            moderation = {kind: 0 for kind in ("warning", "ban", "timeout", "mute")}
            moderation.update(dict(counts.all()))
            moderation["complete"] = source.complete
        return complete, moderation


class CommunityHistory:
    def __init__(self, bot, sessions, config):
        self.bot, self.sessions, self.config = bot, sessions, config
        self.guild_id = config["community_guild_id"]
        self.channels, self.task = {}, None

    def start(self):
        self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def observe_modlog(self, message):
        records = dyno_records(message, self.config)
        if records:
            async with self.sessions.begin() as session:
                await save_mod_records(session, records)

    async def summary(self, user_id):
        return await history_summary(
            self.sessions, self.guild_id, self.config["dyno_log_channel_id"], user_id
        )

    async def inventory_flag(self, value):
        async with self.sessions.begin() as session:
            scope = await session.get(MessageTrackingScope, self.guild_id)
            scope.inventory_complete = value

    async def add_channel(self, channel, me):
        visible = channel.permissions_for(me)
        if (
            channel.guild.id == self.guild_id
            and hasattr(channel, "history")
            and visible.view_channel
            and visible.read_message_history
        ):
            self.channels[channel.id] = channel
            await ensure_cursor(self.sessions, self.guild_id, channel.id)

    async def discover(self):
        guild = self.bot.get_guild(self.guild_id)
        if guild is None or guild.unavailable or guild.me is None:
            raise RuntimeError("Community guild is not ready for history scanning")
        await self.inventory_flag(False)
        parents = await guild.fetch_channels()
        self.channels = {}
        for channel in parents:
            await self.add_channel(channel, guild.me)
        for thread in await guild.active_threads():
            await self.add_channel(thread, guild.me)
        # Process the configured moderation source immediately, before archived thread discovery.
        source = self.channels.get(self.config["dyno_log_channel_id"])
        if source is not None:
            await self.scan(source)
        for parent in parents:
            visible = parent.permissions_for(guild.me)
            if not visible.view_channel or not visible.read_message_history:
                continue
            if isinstance(parent, discord.TextChannel):
                iterators = [
                    parent.archived_threads(limit=None),
                    parent.archived_threads(
                        private=True, joined=not visible.manage_threads, limit=None
                    ),
                ]
            elif isinstance(parent, discord.ForumChannel):
                iterators = [parent.archived_threads(limit=None)]
            else:
                continue
            for iterator in iterators:
                try:
                    async for thread in iterator:
                        await self.add_channel(thread, guild.me)
                        await asyncio.sleep(0.1)
                except discord.Forbidden:
                    # Private archives the bot cannot read are outside accessible history.
                    continue
        await self.inventory_flag(True)
        log.info("Community history inventory: %s accessible channels/threads", len(self.channels))

    async def scan(self, channel):
        cursor = await ensure_cursor(self.sessions, self.guild_id, channel.id)
        if cursor.retry_at is not None and utc(cursor.retry_at) > datetime.now(UTC):
            return cursor.complete
        kwargs = {"limit": 100, "oldest_first": cursor.complete}
        if cursor.complete:
            kwargs["after"] = discord.Object(id=cursor.latest_id)
        elif cursor.before_id:
            kwargs["before"] = discord.Object(id=cursor.before_id)
        try:
            messages = [message async for message in channel.history(**kwargs)]
            complete = await index_history_page(
                self.sessions, self.guild_id, channel.id, messages, self.config
            )
            if (
                channel.id == self.config["dyno_log_channel_id"]
                and not cursor.before_id
                and not cursor.complete
            ):
                log.info(
                    "Dyno history indexing started: first page of %s saved messages processed",
                    len(messages),
                )
            if complete and not cursor.complete:
                log.info("Community historical scan completed for channel %s", channel.id)
            return complete
        except (discord.Forbidden, discord.NotFound):
            async with self.sessions.begin() as session:
                saved = await session.get(CommunityHistoryCursor, channel.id)
                saved.error = "History unavailable"
                saved.retry_at = datetime.now(UTC) + timedelta(minutes=10)
            return True

    async def run(self):
        await self.bot.wait_until_ready()
        discovered = 0
        failures = 0
        while not self.bot.is_closed():
            try:
                if not self.channels or time.monotonic() - discovered >= 600:
                    await self.discover()
                    discovered = time.monotonic()
                failures = 0
                caught_up = True
                channels = sorted(
                    self.channels.values(),
                    key=lambda channel: (
                        channel.id != self.config["dyno_log_channel_id"],
                        channel.id,
                    ),
                )
                for channel in channels:
                    try:
                        if not await self.scan(channel):
                            caught_up = False
                    except (
                        discord.HTTPException,
                        SQLAlchemyError,
                        ValueError,
                        aiohttp.ClientError,
                        OSError,
                        TimeoutError,
                    ):
                        log.warning("Community history page will retry for channel %s", channel.id)
                        caught_up = False
                    await asyncio.sleep(0.25)
                await asyncio.sleep(60 if caught_up else 2)
            except (
                discord.HTTPException,
                discord.ClientException,
                SQLAlchemyError,
                RuntimeError,
                aiohttp.ClientError,
                OSError,
            ):
                failures += 1
                delay = min(30 * 2 ** (failures - 1), 900)
                if failures == 1 or delay == 900:
                    log.warning("Community history discovery paused; retrying in %s seconds", delay)
                await asyncio.sleep(delay)
