import asyncio
import logging
import re
from datetime import datetime
from types import SimpleNamespace

import discord
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from tanos.models import Proposal, PublicationRequest, Transition
from tanos.policy import is_class_x
from tanos.proposal_display import proposal_embed, proposal_logo_files
from tanos.publication import approve, final_publishable, process_publication

log = logging.getLogger(__name__)


class PublishView(discord.ui.View):
    def __init__(self, bot, transition_id, state="pending"):
        super().__init__(timeout=None)
        self.bot, self.transition_id = bot, transition_id
        label = (
            "Published"
            if state == "published"
            else ("Needs review" if state in {"sending", "uncertain"} else "Publish")
        )
        button = discord.ui.Button(
            label=label,
            style=discord.ButtonStyle.primary,
            disabled=state in {"published", "sending", "uncertain"},
            custom_id=f"tanos:publish:{transition_id.hex}",
        )
        button.callback = self.publish
        self.add_item(button)

    async def publish(self, interaction):
        if interaction.guild_id != self.bot.settings.guild_id or interaction.user.bot:
            await interaction.response.send_message(
                "Use Publish in the Board of Advisors server.", ephemeral=True
            )
            return
        member = await interaction.guild.fetch_member(interaction.user.id)
        if not is_class_x({role.id for role in member.roles}):
            await interaction.response.send_message(
                "Only Class-X Overwatch members or holders of The Administrator role may publish.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Who should be pinged in the community?",
            view=PublicationPingView(self, interaction),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def confirm(self, interaction, source, ping_text):
        if interaction.guild_id != self.bot.settings.guild_id or interaction.user.bot:
            await interaction.response.send_message(
                "Publish must be approved in the original Board of Advisors server.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            member = await interaction.guild.fetch_member(interaction.user.id)
            if not is_class_x({role.id for role in member.roles}):
                raise PermissionError(
                    "Only Class-X Overwatch members or holders of The Administrator role may approve community publication"
                )
            destination = await self.bot.publisher.destination()
            ping = await resolve_ping(destination.guild, ping_text)
            await validate_ping_permissions(destination, self.bot.user.id, ping)
            request = await approve(
                self.bot.databases.primary_sessions,
                self.transition_id,
                actor_id=member.id,
                roles={role.id for role in member.roles},
                guild_id=interaction.guild_id,
                channel_id=source.channel_id,
                message_id=source.message.id,
                community_guild_id=self.bot.settings.community_guild_id,
                community_channel_id=self.bot.settings.community_channel_id,
                ping=ping,
            )
            receipt = await self.bot.publisher.process(request.id)
            if receipt.state == "published":
                reply = f"Published: https://discord.com/channels/{receipt.community_guild_id}/{receipt.community_channel_id}/{receipt.message_id}"
            else:
                reply = "Publication needs review. Delivery may have occurred; the bot will not send a duplicate."
            try:
                await self.bot.publisher.sync_buttons()
            except (discord.HTTPException, SQLAlchemyError, ValueError):
                log.warning("Community delivery recorded; storage-button update will retry")
        except (PermissionError, ValueError) as error:
            reply = str(error)
        except discord.HTTPException:
            reply = "Cannot access the community channel. Invite the bot there and grant View Channel, Send Messages, Embed Links and Attach Files."
        except SQLAlchemyError:
            log.error("Publication database step could not be confirmed")
            reply = "Publication could not be confirmed. Approval/ledger records are retained for recovery; do not manually duplicate the community post."
        await interaction.followup.send(reply, ephemeral=True)


async def resolve_ping(guild, text):
    text = text.strip()
    if text.lower() in {"none", "no", ""}:
        return {"roles": [], "users": [], "everyone": False}
    if text in {"@everyone", "@here"}:
        return {"roles": [], "users": [], "everyone": text == "@everyone", "here": text == "@here"}
    roles = await guild.fetch_roles()
    result = {"roles": [], "users": [], "everyone": False}
    for token in text.split(","):
        token = token.strip()
        role = next((r for r in roles if r.name == token and r.id != guild.id), None)
        if role:
            result["roles"].append(role.id)
            continue
        match = re.fullmatch(r"(?:<@([!&]?))?(\d{15,22})>?", token)
        if not match:
            raise ValueError(
                "Enter an exact community role name, role/user ID or mention, @everyone, or none. Separate choices with commas."
            )
        identifier = int(match.group(2))
        role = next((r for r in roles if r.id == identifier and r.id != guild.id), None)
        if role and match.group(1) != "!":
            result["roles"].append(identifier)
        else:
            await guild.fetch_member(identifier)
            result["users"].append(identifier)
    for key in ("roles", "users"):
        result[key] = sorted(set(result[key]))
    if len(result["roles"]) + len(result["users"]) > 10:
        raise ValueError("Choose at most 10 roles or people.")
    return result


def publication_mentions(snapshot):
    ping = snapshot.get("ping", {})
    parts = ["@everyone"] if ping.get("everyone") else (["@here"] if ping.get("here") else [])
    parts += [f"<@&{i}>" for i in ping.get("roles", [])]
    parts += [f"<@{i}>" for i in ping.get("users", [])]
    return " ".join(parts) or None


async def validate_ping_permissions(channel, bot_id, ping):
    member = await channel.guild.fetch_member(bot_id)
    access = channel.permissions_for(member)
    roles = {role.id: role for role in await channel.guild.fetch_roles()}
    if any(identifier not in roles for identifier in ping.get("roles", [])):
        raise ValueError("A selected community role no longer exists.")
    restricted = (
        ping.get("everyone")
        or ping.get("here")
        or any(not roles[identifier].mentionable for identifier in ping.get("roles", []))
    )
    if restricted and not access.mention_everyone:
        raise ValueError(
            "The bot needs Mention Everyone permission to ping that audience. Choose a mentionable role or nobody instead."
        )


class PublicationPingView(discord.ui.View):
    def __init__(self, view, source):
        super().__init__(timeout=300)
        self.view, self.source = view, source
        self.busy = False

    @discord.ui.select(
        placeholder="Choose who to ping",
        options=[
            discord.SelectOption(label="@everyone", value="@everyone"),
            discord.SelectOption(label="@here", value="@here"),
            discord.SelectOption(label="No one", value="none"),
        ],
    )
    async def choose(self, interaction, select):
        if interaction.user.id != self.source.user.id:
            await interaction.response.send_message(
                "This publication prompt belongs to another person.", ephemeral=True
            )
            return
        if self.busy:
            await interaction.response.send_message(
                "This publication choice has already been submitted.", ephemeral=True
            )
            return
        self.busy = True
        await self.view.confirm(interaction, self.source, select.values[0])
        self.stop()


class PublicationController:
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()
        self.synced = {}
        self.task = None

    async def destination(self, request=None):
        settings = self.bot.settings
        if request and request.snapshot["guild_id"] != settings.guild_id:
            raise PermissionError(
                "Publication approval belongs to a different Board of Advisors server"
            )
        if (
            settings.community_guild_id <= 0
            or settings.community_channel_id <= 0
            or settings.community_guild_id == settings.guild_id
        ):
            raise ValueError("Set a separate COMMUNITY_GUILD_ID and COMMUNITY_CHANNEL_ID")
        if request and (
            request.community_guild_id != settings.community_guild_id
            or request.community_channel_id != settings.community_channel_id
        ):
            raise ValueError(
                "Approved destination differs from current configuration; publication needs review"
            )
        channel = await self.bot.fetch_channel(settings.community_channel_id)
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != settings.community_guild_id
        ):
            raise ValueError("Community channel does not belong to the configured community server")
        member = await channel.guild.fetch_member(self.bot.user.id)
        access = channel.permissions_for(member)
        if not (
            access.view_channel
            and access.send_messages
            and access.embed_links
            and access.attach_files
        ):
            raise ValueError(
                "Community channel needs View Channel, Send Messages, Embed Links and Attach Files for the bot"
            )
        if request:
            await validate_ping_permissions(
                channel, self.bot.user.id, request.snapshot.get("ping", {})
            )
        return channel

    async def send(self, request):
        channel = await self.destination(request)
        data = dict(request.snapshot)
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        proposal = SimpleNamespace(**data)
        branding = self.bot.areas.get("branding", {})
        embed = proposal_embed(
            proposal,
            branding,
            approve_count=data["approve_count"],
            reject_count=data["reject_count"],
            published=True,
        )
        files = proposal_logo_files(branding, proposal.origin_area or proposal.area)
        try:
            message = await channel.send(
                content=publication_mentions(request.snapshot),
                embed=embed,
                files=files,
                allowed_mentions=discord.AllowedMentions(
                    everyone=bool(
                        request.snapshot.get("ping", {}).get("everyone")
                        or request.snapshot.get("ping", {}).get("here")
                    ),
                    roles=[
                        discord.Object(id=i)
                        for i in request.snapshot.get("ping", {}).get("roles", [])
                    ],
                    users=[
                        discord.Object(id=i)
                        for i in request.snapshot.get("ping", {}).get("users", [])
                    ],
                    replied_user=False,
                ),
            )
        finally:
            for file in files:
                file.close()
        return message.id

    async def process(self, request_id):
        async with self.lock:
            return await process_publication(
                self.bot.databases.primary_sessions,
                self.bot.databases.ledger_sessions,
                request_id,
                preflight=self.destination,
                send=self.send,
            )

    async def candidates(self):
        async with self.bot.databases.primary_sessions() as session:
            jobs = (
                await session.scalars(
                    select(Transition)
                    .join(Proposal)
                    .where(
                        Transition.storage_state == "posted",
                        Proposal.guild_id == self.bot.settings.guild_id,
                        Proposal.area == Transition.area,
                        Proposal.status == "passed",
                    )
                )
            ).all()
            requests = (await session.scalars(select(PublicationRequest))).all()
        states = {request.transition_id: request.state for request in requests}
        return [
            (job, states.get(job.id, "pending"))
            for job in jobs
            if final_publishable(job.area, job.snapshot["status"], job.snapshot["proposal_type"])
        ]

    async def restore(self):
        for job, state in await self.candidates():
            self.bot.add_view(
                PublishView(self.bot, job.id, state), message_id=job.storage_message_id
            )
        self.task = asyncio.create_task(self.run())

    async def sync_buttons(self):
        for job, state in await self.candidates():
            if self.synced.get(job.storage_message_id) == state:
                continue
            channel = await self.bot.fetch_channel(job.storage_channel_id)
            if channel.guild.id != self.bot.settings.guild_id:
                raise ValueError("Publish storage message is outside the original server")
            try:
                await channel.get_partial_message(job.storage_message_id).edit(
                    view=PublishView(self.bot, job.id, state)
                )
            except discord.NotFound:
                log.warning("Publish storage message %s is missing", job.storage_message_id)
            self.synced[job.storage_message_id] = state

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                async with self.bot.databases.primary_sessions() as session:
                    ids = (
                        await session.scalars(
                            select(PublicationRequest.id)
                            .join(Proposal)
                            .where(
                                PublicationRequest.state == "pending",
                                Proposal.guild_id == self.bot.settings.guild_id,
                            )
                        )
                    ).all()
                for request_id in ids:
                    await self.process(request_id)
                await self.sync_buttons()
            except (discord.HTTPException, SQLAlchemyError, ValueError, PermissionError):
                log.warning("Publication reconciliation paused; existing approval/receipt retained")
            await asyncio.sleep(30)

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
