import asyncio
import logging

import discord
from sqlalchemy import exists, select, update
from sqlalchemy.exc import SQLAlchemyError

from tanos.models import Ballot, Proposal, ProposalPost, Transition
from tanos.proposal_display import proposal_embed, proposal_logo_files
from tanos.voting import StaleRosterError, apply_ballot

log = logging.getLogger(__name__)


def archived_post():
    return exists().where(
        Transition.proposal_id == Proposal.id,
        Transition.source_channel_id == ProposalPost.channel_id,
        Transition.source_message_id == ProposalPost.message_id,
        Transition.deleted.is_(True),
    )


def refreshable_posts(guild_id):
    return (
        select(Proposal.id)
        .join(ProposalPost)
        .where(ProposalPost.state == "posted", Proposal.guild_id == guild_id, ~archived_post())
    )


class VotingView(discord.ui.View):
    def __init__(self, bot, proposal_id, closed=False):
        super().__init__(timeout=None)
        self.bot, self.proposal_id = bot, proposal_id
        for choice, label, style in (
            ("yes", "Approve", discord.ButtonStyle.success),
            ("no", "Reject", discord.ButtonStyle.danger),
        ):
            button = discord.ui.Button(
                label=label,
                style=style,
                disabled=closed,
                custom_id=f"tanos:vote:{proposal_id.hex}:{choice}",
            )

            async def vote(interaction, selected=choice):
                await self.cast(interaction, selected)

            button.callback = vote
            self.add_item(button)

    async def cast(self, interaction, choice):
        if interaction.guild_id != self.bot.settings.guild_id or interaction.user.bot:
            await interaction.response.send_message(
                "Voting is restricted to eligible members of the original server.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            ballot = await self.bot.voting.cast(self.proposal_id, interaction, choice)
            missing = len(ballot.required_ids) - ballot.approve_count - ballot.reject_count
            reply = f"Vote recorded. {ballot.approve_count} Approve / {ballot.reject_count} Reject."
            if choice == "veto":
                reply = "Proposal vetoed by Class-X. Voting is closed; failed storage routing is queued."
            elif ballot.closed_at:
                passed = ballot.approve_count > ballot.reject_count or (
                    self.bot.settings.test_single_approval and ballot.approve_count >= 1
                )
                result = "PASSED" if passed else "FAILED"
                reply += f" Voting is closed: {result}."
            else:
                reply += f" Waiting for {missing} required voter(s)."
        except (PermissionError, ValueError, StaleRosterError) as error:
            reply = str(error)
        except (discord.HTTPException, discord.ClientException):
            reply = "Cannot verify the complete current member list. No vote was recorded; try again later."
        except SQLAlchemyError:
            log.error("Vote transaction failed")
            reply = "Vote storage could not be confirmed. You may press the same button again; it cannot create a second vote."
        await interaction.followup.send(reply, ephemeral=True)


class VotingController:
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()
        self.changed = asyncio.Event()
        self.membership_revision = 0
        self.task = None

    def wake(self):
        self.membership_revision += 1
        self.changed.set()

    async def restore(self):
        async with self.bot.databases.primary_sessions() as session:
            posts = (
                await session.scalars(
                    select(ProposalPost)
                    .join(Proposal)
                    .where(
                        ProposalPost.state == "posted",
                        Proposal.guild_id == self.bot.settings.guild_id,
                        ~archived_post(),
                    )
                )
            ).all()
        for post in posts:
            self.bot.add_view(VotingView(self.bot, post.proposal_id), message_id=post.message_id)
        self.task = asyncio.create_task(self.run())

    async def roster(self):
        guild = self.bot.get_guild(self.bot.settings.guild_id)
        if guild is None or guild.unavailable:
            raise StaleRosterError("Server membership is unavailable; voting remains open")
        revision = self.membership_revision
        roster, all_ids = {}, set()
        async for member in guild.fetch_members(limit=None):
            all_ids.add(member.id)
            if not member.bot:
                roster[member.id] = {role.id for role in member.roles}
        if revision != self.membership_revision or (
            guild.member_count is not None and len(all_ids) != guild.member_count
        ):
            raise StaleRosterError("Membership changed or was incomplete while checking; try again")
        return roster, revision

    async def cast(self, proposal_id, interaction, choice):
        async with self.lock:
            roster, revision = await self.roster()
            ballot = await apply_ballot(
                self.bot.databases.primary_sessions,
                proposal_id,
                self.bot.settings.guild_id,
                roster,
                actor_id=interaction.user.id,
                choice=choice,
                channel_id=interaction.channel_id,
                message_id=interaction.message.id,
                roster_current=lambda: revision == self.membership_revision,
                test_single_approval=self.bot.settings.test_single_approval,
            )
            try:
                await self.render(proposal_id)
                await self.bot.transitions.reconcile()
            except (discord.HTTPException, SQLAlchemyError):
                log.warning("Vote saved; proposal display will retry")
            return ballot

    async def render(self, proposal_id):
        sessions = self.bot.databases.primary_sessions
        async with sessions() as session:
            proposal = await session.get(Proposal, proposal_id)
            ballot = await session.get(Ballot, proposal_id)
            receipt = await session.get(ProposalPost, proposal_id)
            deleted = await session.scalar(
                select(
                    exists().where(
                        Transition.proposal_id == proposal_id,
                        Transition.source_channel_id == receipt.channel_id,
                        Transition.source_message_id == receipt.message_id,
                        Transition.deleted.is_(True),
                    )
                )
            )
        if (
            deleted
            or ballot is None
            or ballot.version == ballot.displayed_version
            or receipt.state != "posted"
        ):
            return
        version = ballot.version
        channel = await self.bot.fetch_channel(receipt.channel_id)
        if channel.guild.id != self.bot.settings.guild_id:
            raise ValueError("Proposal display destination is outside the original server")
        embed = proposal_embed(
            proposal,
            self.bot.areas.get("branding", {}),
            approve_count=ballot.approve_count,
            reject_count=ballot.reject_count,
        )
        files = proposal_logo_files(
            self.bot.areas.get("branding", {}), proposal.origin_area or proposal.area
        )
        try:
            await channel.get_partial_message(receipt.message_id).edit(
                embed=embed,
                attachments=files,
                view=VotingView(self.bot, proposal_id, proposal.status != "submitted"),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        finally:
            for file in files:
                file.close()
        async with sessions.begin() as session:
            await session.execute(
                update(Ballot)
                .where(Ballot.proposal_id == proposal_id, Ballot.version == version)
                .values(displayed_version=version)
            )

    async def refresh(self):
        async with self.lock:
            await self.bot.transitions.reconcile()
            roster, revision = await self.roster()
            async with self.bot.databases.primary_sessions() as session:
                ids = (await session.scalars(refreshable_posts(self.bot.settings.guild_id))).all()
            for proposal_id in ids:
                try:
                    await apply_ballot(
                        self.bot.databases.primary_sessions,
                        proposal_id,
                        self.bot.settings.guild_id,
                        roster,
                        actor_id=self.bot.user.id,
                        roster_current=lambda: revision == self.membership_revision,
                        test_single_approval=self.bot.settings.test_single_approval,
                    )
                    await self.render(proposal_id)
                except StaleRosterError:
                    self.changed.set()
                    break
                except (discord.HTTPException, SQLAlchemyError, ValueError) as error:
                    log.warning(
                        "Proposal %s voting refresh will retry (%s, Discord code %s)",
                        proposal_id,
                        type(error).__name__,
                        getattr(error, "code", "n/a"),
                    )
            await self.bot.transitions.reconcile()

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            self.changed.clear()
            try:
                await self.refresh()
            except (
                discord.HTTPException,
                discord.ClientException,
                StaleRosterError,
                SQLAlchemyError,
            ):
                log.warning("Complete voter roster unavailable; voting remains open")
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=30)
            except TimeoutError:
                pass

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
