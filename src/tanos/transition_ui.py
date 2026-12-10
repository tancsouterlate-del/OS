import logging
from datetime import datetime
from types import SimpleNamespace

import discord
from sqlalchemy import select

from tanos.models import Proposal, Transition
from tanos.proposal_audience import require_oversight_access, require_secret_audience
from tanos.proposal_display import proposal_embed, proposal_logo_files, stored_proposal_embed
from tanos.publication import final_publishable
from tanos.transitions import plan_transition, process_transition
from tanos.voter_ping import ping_representatives

log = logging.getLogger(__name__)


class TransitionController:
    def __init__(self, bot):
        self.bot = bot

    async def channel(self, channel_id, job):
        channel = await self.bot.fetch_channel(channel_id)
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != self.bot.settings.guild_id
        ):
            raise ValueError(
                "Transition destination must be in the original Board of Advisors server"
            )
        member = await channel.guild.fetch_member(self.bot.user.id)
        access = channel.permissions_for(member)
        if not (
            access.view_channel
            and access.send_messages
            and access.embed_links
            and access.attach_files
        ):
            raise ValueError(
                "Transition channel needs View Channel, Send Messages, Embed Links and Attach Files"
            )
        if job.snapshot["proposal_type"] == "secret":
            await require_secret_audience(channel, job.area, member)
        else:
            await require_oversight_access(channel)
        return channel

    async def preflight(self, job):
        await self.channel(job.storage_channel_id, job)
        if job.next_channel_id:
            await self.channel(job.next_channel_id, job)

    async def send(self, job, storage):
        channel = await self.channel(
            job.storage_channel_id if storage else job.next_channel_id, job
        )
        data = dict(job.snapshot)
        data["created_at"] = datetime.fromisoformat(data["created_at"])
        proposal = SimpleNamespace(**data)
        branding = self.bot.areas.get("branding", {})
        if storage:
            embed = stored_proposal_embed(
                proposal,
                branding,
                approve_count=data["approve_count"],
                reject_count=data["reject_count"],
            )
            if final_publishable(job.area, data["status"], data["proposal_type"]):
                from tanos.publication_ui import PublishView

                view = PublishView(self.bot, job.id)
            else:
                view = None
        else:
            from tanos.voting_ui import VotingView

            embed = proposal_embed(proposal, branding)
            view = VotingView(self.bot, job.proposal_id)
        origin = proposal.origin_area or proposal.area
        files = proposal_logo_files(branding, origin)
        try:
            message = await channel.send(
                embed=embed, files=files, view=view, allowed_mentions=discord.AllowedMentions.none()
            )
        finally:
            for file in files:
                file.close()
        if not storage:
            await ping_representatives(channel)
        return message.id

    async def delete(self, job):
        channel = await self.bot.fetch_channel(job.source_channel_id)
        if channel.guild.id != self.bot.settings.guild_id:
            raise ValueError("Original message belongs to a different server")
        try:
            await channel.get_partial_message(job.source_message_id).delete()
        except discord.NotFound:
            pass

    async def process(self, job):
        result = await process_transition(
            self.bot.databases.primary_sessions,
            job.id,
            preflight=self.preflight,
            send_storage=lambda item: self.send(item, True),
            send_next=lambda item: self.send(item, False),
            delete_original=self.delete,
            actor_id=self.bot.user.id,
        )
        if result.activated and result.next_state == "posted":
            from tanos.voting_ui import VotingView

            self.bot.add_view(
                VotingView(self.bot, result.proposal_id), message_id=result.next_message_id
            )
        return result

    async def reconcile(self):
        sessions = self.bot.databases.primary_sessions
        async with sessions() as session:
            ids = (
                await session.scalars(
                    select(Proposal.id).where(
                        Proposal.guild_id == self.bot.settings.guild_id,
                        Proposal.status.in_(["passed", "failed", "vetoed"]),
                    )
                )
            ).all()
        for proposal_id in ids:
            try:
                await plan_transition(
                    sessions, proposal_id, self.bot.areas, actor_id=self.bot.user.id
                )
            except (KeyError, ValueError):
                log.warning("Proposal transition needs channel configuration; original retained")
        async with sessions() as session:
            jobs = (
                await session.scalars(select(Transition).where(Transition.deleted.is_(False)))
            ).all()
        for job in jobs:
            try:
                await self.process(job)
            except (discord.HTTPException, ValueError):
                # Preflight/deletion are safe to retry; send receipts freeze uncertain creates.
                log.warning("Proposal transition pending; original retained")
