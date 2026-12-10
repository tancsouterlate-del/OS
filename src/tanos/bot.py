import logging
import os

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy.exc import SQLAlchemyError

from tanos.appeals_ui import Appeals
from tanos.background_checks import BackgroundChecks
from tanos.config import AREA_ROLES, load_areas
from tanos.db import Databases
from tanos.missing_votes import show_missing_votes
from tanos.policy import permissions
from tanos.promotions import PromotionController
from tanos.proposal_chat import ProposalDMView
from tanos.proposal_input import proposal_choices
from tanos.publication_ui import PublicationController
from tanos.suggestions import SuggestionController
from tanos.transition_ui import TransitionController
from tanos.veto_reaction import handle_veto_reaction
from tanos.voting_ui import VotingController

log = logging.getLogger(__name__)


class TanOSBot(commands.Bot):
    def __init__(self, settings):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.dm_messages = True
        intents.members = True
        intents.guild_reactions = True
        intents.guild_messages = True
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.proposal_sessions = {}
        self.areas = load_areas(settings.areas_path)
        self.databases = Databases(settings.primary_url, settings.ledger_url)
        self.voting = VotingController(self)
        self.transitions = TransitionController(self)
        self.publisher = PublicationController(self)
        self.suggestions = SuggestionController(self)
        self.bugs = SuggestionController(self, "config/bugs.json")
        self.promotions = PromotionController(self)
        self.background = BackgroundChecks(self)
        self.appeals = Appeals(self)
        for name, description, callback in (
            ("appeal", "Appeal a game or Discord ban.", self.appeals.appeal),
            ("appeal-status", "Check your ban appeal decisions.", self.appeals.status),
        ):
            command = app_commands.Command(name=name, description=description, callback=callback)
            command.guild_only = True
            self.tree.add_command(command, guild=discord.Object(id=self.appeals.config["guild_id"]))
        bgc_command = app_commands.Command(
            name="bgc",
            description="Private background check of a community member.",
            callback=self.background.check,
        )
        bgc_command.guild_only = True
        self.tree.add_command(bgc_command, guild=discord.Object(id=self.background.review_guild_id))
        apply_command = app_commands.Command(
            name="apply",
            description="Apply for a Class rank, and or Department",
            callback=self.promotions.apply,
        )
        apply_command.guild_only = True
        blacklist_command = app_commands.Command(
            name="blacklist",
            description="Manage the application blacklist",
            callback=self.promotions.blacklist_command,
        )
        blacklist_command.guild_only = True
        blacklist_command.default_permissions = discord.Permissions(administrator=True)
        self.tree.add_command(
            blacklist_command, guild=discord.Object(id=self.promotions.config["discord_guild_id"])
        )
        self.tree.add_command(
            apply_command, guild=discord.Object(id=self.promotions.config["discord_guild_id"])
        )
        self.tree.add_command(
            app_commands.Command(
                name="tanos_status", description="Bot status", callback=self.status_command
            )
        )
        self.tree.add_command(
            app_commands.Command(
                name="tanos_permissions",
                description="Check your department roles",
                callback=self.permissions_command,
            )
        )
        proposal_command = app_commands.Command(
            name="propose",
            description="Submit a proposal",
            callback=self.propose_command,
        )
        proposal_command.guild_only = True
        self.tree.add_command(proposal_command)
        missing_command = app_commands.Command(
            name="missing-votes",
            description="Check who still needs to vote on a proposal.",
            callback=self.missing_votes_command,
        )
        missing_command.guild_only = True
        self.tree.add_command(missing_command)

    async def setup_hook(self):
        await self.databases.check()
        if os.getenv("QUOTAS_ENABLED", "false").lower() == "true":
            from tanos.in_requests_ui import InRequests
            from tanos.quota_ui import Quotas

            security_guild = discord.Object(id=1120366293304999936)
            await self.add_cog(Quotas(self), guilds=[security_guild])
            await self.add_cog(InRequests(self), guilds=[security_guild])
            await self.tree.sync(guild=security_guild)
        await self.voting.restore()
        await self.publisher.restore()
        await self.suggestions.restore()
        await self.bugs.restore()
        await self.promotions.start()
        await self.background.start()
        await self.appeals.start()
        await self.tree.sync(guild=discord.Object(id=self.appeals.config["guild_id"]))
        await self.tree.sync(guild=discord.Object(id=self.background.review_guild_id))
        guild = discord.Object(id=self.settings.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        if self.settings.sync_commands:
            await self.tree.sync(
                guild=discord.Object(id=self.promotions.config["discord_guild_id"])
            )

    async def on_raw_reaction_add(self, payload):
        await handle_veto_reaction(self, payload)
        try:
            await self.promotions.reaction(payload)
        except (discord.HTTPException, SQLAlchemyError, ValueError, RuntimeError, TimeoutError):
            log.warning("Application reaction processing paused; saved decisions will retry")
        try:
            await self.suggestions.reaction(payload)
        except (discord.HTTPException, SQLAlchemyError, ValueError):
            log.warning(
                "Suggestion reaction could not be processed; tracked suggestions will retry"
            )

    async def allowed(self, interaction):
        if interaction.guild_id != self.settings.guild_id:
            await interaction.response.send_message(
                "This command is restricted to the configured server.", ephemeral=True
            )
            return False
        return True

    async def status_command(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.send_message(
            "TanOS is online. Submission, voting, Class-X veto, storage, progression and Class-X-approved community publication are enabled. Management recovery is not yet implemented.",
            ephemeral=True,
        )

    async def permissions_command(self, interaction: discord.Interaction, area: str):
        if not await self.allowed(interaction):
            return
        if area not in AREA_ROLES:
            await interaction.response.send_message(
                "Areas: " + ", ".join(AREA_ROLES), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            member = await interaction.guild.fetch_member(interaction.user.id)
        except (discord.HTTPException, AttributeError):
            await interaction.followup.send(
                "Cannot verify current roles; access denied.", ephemeral=True
            )
            return
        result = permissions(area, {r.id for r in member.roles}, AREA_ROLES[area])
        await interaction.followup.send(
            f"Propose: {result.propose}; vote: {result.vote}; veto: {result.veto}; "
            f"approve publication: {result.approve_publication}. Voting uses current role membership; Class-X publication approval is enabled. Class-X veto is available during voting.",
            ephemeral=True,
        )

    @app_commands.describe(proposal="Proposal code (MOTION-0001) or current Discord message link")
    async def missing_votes_command(self, interaction: discord.Interaction, proposal: str):
        await show_missing_votes(self, interaction, proposal)

    async def propose_command(self, interaction: discord.Interaction):
        if not await self.allowed(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            member = await interaction.guild.fetch_member(interaction.user.id)
            choices = proposal_choices({role.id for role in member.roles})
            if not choices:
                await interaction.followup.send(
                    "Your current roles do not permit department proposals.", ephemeral=True
                )
                return
            view = ProposalDMView(self, interaction.guild_id, member.id, interaction.id, choices)
            dm = await member.create_dm()
            view.dm_channel_id = dm.id
            previous = self.proposal_sessions.get(member.id)
            if previous:
                async with previous.lock:
                    await previous.cancel()
            text = view.introduction()
            view.message = await dm.send(
                text, view=view, allowed_mentions=discord.AllowedMentions.none()
            )
            self.proposal_sessions[member.id] = view
            await interaction.followup.send(
                "I sent your proposal form in a DM. It expires in 10 minutes.", ephemeral=True
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I couldn't access your membership or send a DM. Check your server privacy settings and allow direct messages, then try again.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.followup.send(
                "Could not verify your roles or send the form. Try again later.", ephemeral=True
            )

    async def on_ready(self):
        log.info("TanOS connected")
        if self.settings.test_single_approval:
            log.warning("Temporary test voting enabled: one approval passes each stage")

    async def on_member_update(self, before, after):
        if after.guild.id == self.settings.guild_id and before.roles != after.roles:
            self.voting.wake()

    async def on_member_join(self, member):
        if member.guild.id == self.settings.guild_id:
            self.voting.wake()

    async def on_member_remove(self, member):
        if member.guild.id == self.settings.guild_id:
            self.voting.wake()

    async def on_guild_role_delete(self, role):
        if role.guild.id == self.settings.guild_id:
            self.voting.wake()

    async def on_raw_message_edit(self, payload):
        try:
            await self.background.log_edited(payload)
        except Exception:
            log.exception("Updated Dyno record could not be indexed")

    async def on_message(self, message):
        try:
            await self.background.observe(message)
        except Exception:
            log.exception("Community message activity could not be recorded")
        if message.guild is not None:
            try:
                await self.suggestions.on_message(message)
            except (discord.HTTPException, SQLAlchemyError, ValueError):
                log.warning("Suggestion registration/reactions could not be confirmed")
            try:
                await self.bugs.on_message(message)
            except (discord.HTTPException, SQLAlchemyError, ValueError):
                log.warning("Bug report registration/delivery could not be confirmed")
        if message.guild is None and not message.author.bot:
            try:
                if await self.appeals.receive_message(message):
                    return
            except Exception:
                log.exception("Appeal DM conversation could not continue")
                return
            session = self.proposal_sessions.get(message.author.id)
            if session:
                try:
                    await session.receive_message(message)
                except discord.HTTPException:
                    log.error("Proposal DM response failed")

    async def close(self):
        await self.appeals.close()
        await self.background.close()
        await self.promotions.close()
        await self.bugs.close()
        await self.suggestions.close()
        await self.publisher.close()
        await self.voting.close()
        for session in self.proposal_sessions.values():
            session.expiry_task.cancel()
            session.title = session.body = session.links = ""
            session.stop()
        self.proposal_sessions.clear()
        try:
            await super().close()
        finally:
            await self.databases.close()
