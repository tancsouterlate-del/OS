"""Private IOB checks with community tenure, observed message counts and Roblox rank."""

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from quota.roblox import resolve_username
from tanos.alt_profile import alt_profile
from tanos.alt_risk import alt_risk_card
from tanos.background_profile import (
    discord_card,
    roblox_card,
    roblox_outline,
)
from tanos.class_terms import class_terms
from tanos.models import MessageTrackingScope, ObservedMessage
from tanos.priority_e_records import priority_e_card

log = logging.getLogger(__name__)


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def insert_for(session, model):
    return (pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert)(model)


async def ensure_tracking(sessions, guild_id, started_at=None):
    started_at = started_at or datetime.now(UTC)
    async with sessions.begin() as session:
        await session.execute(
            insert_for(session, MessageTrackingScope)
            .values(
                guild_id=guild_id,
                started_at=started_at,
            )
            .on_conflict_do_nothing(index_elements=["guild_id"])
        )
        scope = await session.get(MessageTrackingScope, guild_id)
        return utc(scope.started_at)


async def record_message(sessions, guild_id, message_id, author_id, created_at):
    async with sessions.begin() as session:
        await session.execute(
            insert_for(session, ObservedMessage)
            .values(
                guild_id=guild_id,
                message_id=message_id,
                author_id=author_id,
                created_at=created_at,
            )
            .on_conflict_do_nothing(index_elements=["message_id"])
        )


async def message_total(sessions, guild_id, author_id):
    async with sessions() as session:
        scope = await session.get(MessageTrackingScope, guild_id)
        if scope is None:
            raise RuntimeError("Message tracking is not ready yet")
        count = await session.scalar(
            select(func.count())
            .select_from(ObservedMessage)
            .where(
                ObservedMessage.guild_id == guild_id,
                ObservedMessage.author_id == author_id,
            )
        )
        return count, utc(scope.started_at)


def discord_user_id(text):
    match = re.fullmatch(r"(?:<@!?(\d{15,22})>|(\d{15,22}))", text.strip())
    if not match:
        raise ValueError("Enter the community member's Discord user ID or @mention.")
    identifier = int(match[1] or match[2])
    if not 0 < identifier < 2**63:
        raise ValueError("Enter a valid Discord user ID.")
    return identifier


async def monarch_rank(http, user_id, group_id):
    cursor, seen = "", set()
    while True:
        params = {"cursor": cursor} if cursor else {}
        async with http.get(
            f"https://groups.roblox.com/v2/users/{user_id}/groups/roles", params=params
        ) as response:
            if response.status != 200:
                raise RuntimeError(f"Roblox group lookup returned HTTP {response.status}")
            data = await response.json()
        for entry in data["data"]:
            if entry["group"]["id"] == group_id:
                roles = entry.get("roles") or [entry["role"]]
                return class_terms(max(roles, key=lambda role: role["rank"])["name"])
        cursor = data.get("nextPageCursor")
        if not cursor:
            return "Not a Monarch Corporation member"
        if cursor in seen:
            raise RuntimeError("Roblox returned incomplete group information")
        seen.add(cursor)


def background_embed(
    member, count, started_at, rank, now=None, moderation=None, history_complete=False
):
    now = now or datetime.now(UTC)
    embed = discord.Embed(
        title="General Information", description=f"**Member:** <@{member.id}>", colour=0x2ECC71
    )
    if member.joined_at is None:
        tenure = "Join date unavailable"
    else:
        joined = utc(member.joined_at)
        hours = max(0, int((now - joined).total_seconds() // 3600))
        duration = f"{hours // 24} days" if hours >= 24 else f"{hours} hours"
        tenure = f"{duration}\nJoined {discord.utils.format_dt(joined, style='F')}"
    embed.add_field(name="Time in Monarch Corporation Server", value=tenure, inline=False)
    messages = f"{count:,}"
    embed.add_field(name="Messages Sent", value=messages, inline=False)
    embed.add_field(name="Current Rank", value=class_terms(rank), inline=False)

    def recorded(kind):
        if moderation is None:
            return "Unavailable"
        return f"{moderation[kind]:,}"

    embed.add_field(name="Warnings", value=recorded("warning"), inline=False)
    embed.add_field(name="Bans", value=recorded("ban"), inline=False)
    misc = (
        "Unavailable"
        if moderation is None
        else f"{moderation['timeout']:,} timeouts · {moderation['mute']:,} mutes"
    )
    until = getattr(member, "timed_out_until", None)
    if until is not None and utc(until) > now:
        misc += f"\nCurrently timed out until {discord.utils.format_dt(until, style='F')}"
    embed.add_field(name="Miscellaneous Punishments", value=misc, inline=False)
    return embed


class BackgroundChecks:
    def __init__(self, bot):
        self.bot = bot
        self.config = json.loads(Path("config/background_checks.json").read_text(encoding="utf-8"))
        self.guild_id = self.config["community_guild_id"]
        self.review_guild_id = self.config["review_guild_id"]
        self.started_at = None
        self.http = None
        self.history = None

    @property
    def sessions(self):
        return self.bot.databases.primary_sessions

    async def start(self):
        if self.config["enabled"]:
            self.started_at = await ensure_tracking(self.sessions, self.guild_id)
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
            if self.config.get("history_backfill_enabled"):
                from tanos.background_history import CommunityHistory

                self.history = CommunityHistory(self.bot, self.sessions, self.config)
                self.history.start()
            log.info("Community message tracking ready; BGC review guild %s", self.review_guild_id)

    async def close(self):
        if self.history is not None:
            await self.history.close()
        if self.http is not None:
            await self.http.close()

    async def observe(self, message):
        if (
            self.history is not None
            and message.guild is not None
            and message.guild.id == self.guild_id
        ):
            await self.history.observe_modlog(message)
        if (
            not self.config["enabled"]
            or self.started_at is None
            or message.guild is None
            or message.guild.id != self.guild_id
            or message.author.bot
            or message.webhook_id
            or message.type not in {discord.MessageType.default, discord.MessageType.reply}
            or utc(message.created_at) < self.started_at
        ):
            return
        await record_message(
            self.sessions, self.guild_id, message.id, message.author.id, message.created_at
        )

    async def log_edited(self, payload):
        if (
            self.history is None
            or payload.guild_id != self.guild_id
            or payload.channel_id != self.config["dyno_log_channel_id"]
        ):
            return
        channel = self.bot.get_channel(payload.channel_id) or await self.bot.fetch_channel(
            payload.channel_id
        )
        try:
            message = await channel.fetch_message(payload.message_id)
        except discord.NotFound:
            return
        await self.history.observe_modlog(message)

    async def resolve_member(self, guild, reference):
        reference = reference.strip()
        force_roblox = reference.casefold().startswith("roblox:")
        if force_roblox:
            reference = reference.split(":", 1)[1].strip()
        else:
            try:
                user_id = discord_user_id(reference)
            except ValueError:
                pass
            else:
                try:
                    return await guild.fetch_member(user_id), None
                except discord.NotFound as error:
                    raise ValueError(
                        "That user is not currently in the community server."
                    ) from error
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", reference):
            raise ValueError("Enter a Roblox username, Discord user ID, or @mention.")
        link = self.bot.promotions.bloxlink
        if link is None:
            raise ValueError("Bloxlink is unavailable. Try again later or use a Discord user ID.")
        roblox_id, _ = await resolve_username(self.http, reference)
        matches = {}
        for candidate in await link.reverse_lookup(roblox_id):
            try:
                member = await guild.fetch_member(candidate)
            except discord.NotFound:
                continue
            if member.bot:
                continue
            try:
                selected = await link.lookup(member.id)
            except PermissionError:
                continue
            if selected == roblox_id:
                matches[member.id] = member
        if not matches:
            raise ValueError(
                "No current community member is verified with that Roblox account. Use their Discord user ID instead."
            )
        if len(matches) > 1:
            raise ValueError(
                "That Roblox account matches multiple community members. Use the person's Discord user ID."
            )
        return next(iter(matches.values())), roblox_id

    @app_commands.describe(user="Roblox username, Discord user ID, or @mention")
    async def check(self, interaction: discord.Interaction, user: str):
        if (
            interaction.guild_id != self.review_guild_id
            or interaction.user.bot
            or not self.config["enabled"]
        ):
            await interaction.response.send_message(
                "Use /bgc in the Intelligence Operations Bureau server.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            requester = await interaction.guild.fetch_member(interaction.user.id)
            if requester.bot:
                raise PermissionError("Only current human members of the IOB server can use /bgc.")
            guild = self.bot.get_guild(self.guild_id) or await self.bot.fetch_guild(self.guild_id)
            member, roblox_id = await self.resolve_member(guild, user)
            if member.bot:
                raise ValueError("Choose a community member rather than a bot.")
            link = self.bot.promotions.bloxlink
            if link is None:
                rank = "Bloxlink verification is temporarily unavailable"
            else:
                try:
                    if roblox_id is None:
                        roblox_id = await link.lookup(member.id)
                    rank = await monarch_rank(self.http, roblox_id, self.config["roblox_group_id"])
                except PermissionError:
                    rank = "No Roblox account verified with Bloxlink in the community server"
                except (
                    RuntimeError,
                    aiohttp.ClientError,
                    TimeoutError,
                    KeyError,
                    TypeError,
                    ValueError,
                ):
                    rank = "Roblox rank lookup is temporarily unavailable"
            if roblox_id is not None:
                outline, extra = await asyncio.gather(
                    roblox_outline(self.http, roblox_id), alt_profile(self.http, roblox_id)
                )
                outline.update(extra)
            else:
                outline = {}
            complete, moderation = (
                await self.history.summary(member.id) if self.history is not None else (False, None)
            )
            count, started_at = await message_total(self.sessions, self.guild_id, member.id)
            membership = background_embed(
                member, count, started_at, rank, moderation=moderation, history_complete=complete
            )
            records = await priority_e_card(self.http, roblox_id, outline)
            cards = [
                roblox_card(roblox_id, outline),
                membership,
                discord_card(member),
                records,
                alt_risk_card(member, outline, count, complete),
            ]
            # Any current human IOB member is permitted, regardless of role.
            await interaction.guild.fetch_member(interaction.user.id)
            await interaction.channel.send(
                embeds=cards,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await interaction.edit_original_response(content="Report posted.")
        except (ValueError, PermissionError) as error:
            await interaction.followup.send(str(error), ephemeral=True)
        except discord.NotFound:
            await interaction.followup.send(
                "Your IOB server membership could not be verified.", ephemeral=True
            )
        except Exception:
            log.exception("Background check could not finish")
            await interaction.followup.send(
                "Could not retrieve community membership or message counts. Try again later.",
                ephemeral=True,
            )
