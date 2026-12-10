import asyncio
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import aiohttp
import discord
from sqlalchemy import BigInteger, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from tanos.bloxlink import Bloxlink
from tanos.class_terms import class_terms
from tanos.models import PromotionApplication
from tanos.promotion_rules import application_name, load_promotions
from tanos.proposal_display import LOGO_DIRECTORY
from tanos.roblox_groups import RobloxGroups, cloud_session

log = logging.getLogger(__name__)


def application_logo(name):
    return {
        "The Directive": "directive.png",
        "Security Corps": "security.png",
        "Research Institute": "research.png",
        "Logistics and Engineering Services": "logistics.png",
        "Monarch Human Services": "human_services.webp",
    }.get(application_name(name), "monarch.png")


async def store_application(sessions, request_id, user_id, snapshot):
    async with sessions.begin() as session:
        if session.bind.dialect.name == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": user_id})
        existing = await session.get(PromotionApplication, request_id)
        if existing:
            intake_snapshot = {
                key: value
                for key, value in existing.snapshot.items()
                if key not in {"roblox_profile", "recent_applications", "spam_count", "accepted"}
            }
            if existing.user_id != user_id or intake_snapshot != snapshot:
                raise PermissionError("Application request ID was already used")
            return existing.id
        active = await session.scalar(
            select(PromotionApplication.id).where(
                PromotionApplication.user_id == user_id, PromotionApplication.state != "done"
            )
        )
        if active:
            raise ValueError("You already have an application awaiting completion")
        session.add(
            PromotionApplication(
                id=request_id, user_id=user_id, snapshot=snapshot, state="pending", receipts={}
            )
        )
    return request_id


async def decide(
    sessions, application_id, actor_id, guild_id, channel_id, message_id, feedback, accepted
):
    if not isinstance(feedback, str) or len(feedback.strip()) > 1000:
        raise ValueError("Feedback must contain 1–1000 characters")
    async with sessions.begin() as session:
        item = await session.scalar(
            select(PromotionApplication)
            .where(PromotionApplication.id == application_id)
            .with_for_update()
        )
        if item is None or item.state not in {"review", "denial_feedback"}:
            raise ValueError("This application is no longer awaiting review")
        if item.state == "denial_feedback" and (
            accepted or item.reviewer_id != actor_id or not feedback.strip()
        ):
            raise PermissionError("Only the rejecting reviewer can supply the denial reason")
        if (guild_id, channel_id, message_id) != (
            item.snapshot["discord_guild_id"],
            item.snapshot["review_channel_id"],
            item.receipts["review"]["id"],
        ):
            raise PermissionError("Use the original application review message")
        item.reviewer_id, item.feedback = actor_id, feedback.strip()
        item.state = "approved" if accepted else "failed"
        item.snapshot = dict(item.snapshot, accepted=accepted)


class FeedbackModal(discord.ui.Modal, title="Application feedback"):
    feedback = discord.ui.TextInput(
        label="Feedback to the applicant", style=discord.TextStyle.paragraph, max_length=1000
    )

    def __init__(self, controller, application_id, source, accepted):
        super().__init__(timeout=600)
        self.controller, self.application_id, self.source, self.accepted = (
            controller,
            application_id,
            source,
            accepted,
        )

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if interaction.user.id != self.source.user.id:
                raise PermissionError("This feedback form belongs to another reviewer")
            await self.controller.authorize(interaction, self.application_id, self.source)
            await decide(
                self.controller.sessions,
                self.application_id,
                interaction.user.id,
                self.source.guild_id,
                self.source.channel_id,
                self.source.message.id,
                str(self.feedback),
                self.accepted,
            )
            reply = "Confirmed"
        except (PermissionError, ValueError) as error:
            reply = str(error)
        except (discord.HTTPException, SQLAlchemyError):
            reply = "Could not confirm access or save the decision; try again."
        await interaction.followup.send(reply, ephemeral=True)


class ApplicationView(discord.ui.View):
    def __init__(self, controller, application_id):
        super().__init__(timeout=None)
        for accepted, label, style in (
            (True, "Approve", discord.ButtonStyle.success),
            (False, "Deny", discord.ButtonStyle.danger),
        ):
            button = discord.ui.Button(
                label=label,
                style=style,
                custom_id=f"tanos:application:{application_id.hex}:{int(accepted)}",
            )

            async def callback(interaction, decision=accepted):
                if decision:
                    await interaction.response.defer(ephemeral=True, thinking=True)
                    try:
                        await controller.authorize(interaction, application_id, interaction)
                        await decide(
                            controller.sessions,
                            application_id,
                            interaction.user.id,
                            interaction.guild_id,
                            interaction.channel_id,
                            interaction.message.id,
                            "",
                            True,
                        )
                        reply = "Confirmed"
                    except (PermissionError, ValueError) as error:
                        reply = str(error)
                    except (discord.HTTPException, SQLAlchemyError):
                        reply = "Cannot confirm approval; try again."
                    await interaction.followup.send(reply, ephemeral=True)
                    return
                try:
                    await controller.authorize(interaction, application_id, interaction)
                    await interaction.response.send_modal(
                        FeedbackModal(controller, application_id, interaction, decision)
                    )
                except (PermissionError, ValueError) as error:
                    await interaction.response.send_message(str(error), ephemeral=True)
                except (discord.HTTPException, SQLAlchemyError):
                    await interaction.response.send_message(
                        "Cannot verify reviewer access; try again.", ephemeral=True
                    )

            button.callback = callback
            self.add_item(button)


class DenialReasonView(discord.ui.View):
    def __init__(self, controller, application_id):
        super().__init__(timeout=None)
        button = discord.ui.Button(
            label="Give denial reason", custom_id=f"tanos:denial:{application_id.hex}"
        )

        async def callback(interaction):
            async with controller.sessions() as session:
                item = await session.get(PromotionApplication, application_id)
            if (
                item is None
                or item.state != "denial_feedback"
                or interaction.user.id != item.reviewer_id
            ):
                await interaction.response.send_message(
                    "This form is no longer available to you.", ephemeral=True
                )
                return
            source = SimpleNamespace(
                user=interaction.user,
                guild_id=item.snapshot["discord_guild_id"],
                channel_id=item.snapshot["review_channel_id"],
                message=SimpleNamespace(id=item.receipts["review"]["id"]),
            )
            try:
                await controller.authorize(interaction, application_id, source)
                await interaction.response.send_modal(
                    FeedbackModal(controller, application_id, source, False)
                )
            except (PermissionError, ValueError) as error:
                await interaction.response.send_message(str(error), ephemeral=True)

        button.callback = callback
        self.add_item(button)


class PromotionController:
    def __init__(self, bot):
        self.bot, self.sessions = bot, bot.databases.primary_sessions
        self.config = load_promotions()
        self.http = self.task = self.groups = None
        self.bloxlink = None
        self.drafts = {}
        self.blacklist_path = Path("data/application_blacklist.json")

    def blacklist(self):
        if not self.blacklist_path.exists():
            return {}
        return json.loads(self.blacklist_path.read_text(encoding="utf-8"))

    def check_blacklist(self, discord_id=None, roblox_id=None):
        records = self.blacklist()
        if (discord_id is not None and str(discord_id) in records) or (
            roblox_id is not None
            and any(record["roblox_id"] == roblox_id for record in records.values())
        ):
            raise PermissionError("You are blacklisted from applying.")

    async def blacklist_command(
        self,
        interaction: discord.Interaction,
        action: Literal["add", "remove", "check"],
        user: discord.User,
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if interaction.guild_id != self.config["discord_guild_id"]:
            await interaction.followup.send(
                "Use this command in the community server.", ephemeral=True
            )
            return
        member = await interaction.guild.fetch_member(interaction.user.id)
        if not member.guild_permissions.administrator:
            await interaction.followup.send(
                "Only server administrators can manage the application blacklist.", ephemeral=True
            )
            return
        records = self.blacklist()
        if action == "add":
            try:
                roblox_id = await self.bloxlink.lookup(user.id)
            except PermissionError:
                roblox_id = None
            records[str(user.id)] = {"roblox_id": roblox_id, "administrator_id": member.id}
        elif action == "remove":
            records.pop(str(user.id), None)
        else:
            await interaction.followup.send(
                "Blacklisted." if str(user.id) in records else "Not blacklisted.", ephemeral=True
            )
            return
        self.blacklist_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.blacklist_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(records, indent=2), encoding="utf-8")
        temporary.replace(self.blacklist_path)
        draft = self.drafts.get(user.id)
        if action == "add" and draft:
            draft.end()
        await interaction.followup.send(
            "Blacklisted." if action == "add" else "Removed from blacklist.", ephemeral=True
        )

    async def start(self):
        if not self.config["enabled"]:
            return
        key = os.getenv("ROBLOX_OPEN_CLOUD_KEY", "")
        bloxlink_key = os.getenv("BLOXLINK_API_KEY", "")
        if not key or not bloxlink_key:
            raise ValueError("Applications require Roblox Open Cloud and Bloxlink API keys")
        self.http = cloud_session()
        self.groups = RobloxGroups(self.http, self.config["roblox_group_id"], key)
        self.bloxlink = Bloxlink(self.http, self.config["discord_guild_id"], bloxlink_key)
        # Discord-only intake: no HTTP listener, game token, or public backend is needed.
        self.task = asyncio.create_task(self.run())

    async def restore_reactions(self):
        async with self.sessions() as session:
            items = (
                await session.scalars(
                    select(PromotionApplication).where(PromotionApplication.state == "review")
                )
            ).all()
        for item in items:
            try:
                channel = await self.channel(item, "review_channel_id")
                message = await channel.fetch_message(item.receipts["review"]["id"])
                await message.edit(view=None)
                await message.add_reaction("✅")
                await message.add_reaction("❌")
            except (discord.HTTPException, ValueError):
                log.warning("Application %s review reactions could not be restored", item.id)
        async with self.sessions() as session:
            pending = (
                await session.scalars(
                    select(PromotionApplication).where(
                        PromotionApplication.state == "denial_feedback"
                    )
                )
            ).all()
        for item in pending:
            self.bot.add_view(DenialReasonView(self, item.id))

    async def apply(self, interaction):
        if interaction.guild_id != self.config["discord_guild_id"] or interaction.user.bot:
            await interaction.response.send_message(
                "Use /apply in the community server.", ephemeral=True
            )
            return
        if not self.config["enabled"] or self.groups is None or self.bloxlink is None:
            await interaction.response.send_message(
                "Applications are not enabled yet; staff must configure Bloxlink and Roblox access.",
                ephemeral=True,
            )
            return
        if interaction.user.id in self.drafts:
            await interaction.response.send_message(
                "Finish or cancel your current application form first.", ephemeral=True
            )
            return
        from tanos.promotion_forms import PriorityView

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            self.check_blacklist(discord_id=interaction.user.id)
            user_id = await self.bloxlink.lookup(interaction.user.id)
            rank = await self.groups.rank(user_id)
            options = await self.available_applications(user_id, rank, interaction.user.id)
        except PermissionError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        except (aiohttp.ClientError, RuntimeError, TimeoutError):
            await interaction.followup.send(
                "Cannot verify your account or rank. Try again later.", ephemeral=True
            )
            return
        if not options:
            await interaction.followup.send(
                "No applications are currently available for your rank.", ephemeral=True
            )
            return
        await interaction.followup.send(
            "Choose what you want to apply for:",
            view=PriorityView(self, interaction, options),
            ephemeral=True,
        )

    async def available_applications(self, user_id, rank, discord_id=None):
        self.check_blacklist(discord_id, user_id)
        if rank == 2:
            raise PermissionError("Class E members cannot apply.")
        departments = [a for a in self.config["applications"].values() if a.get("department")]
        memberships = await self.groups.public_memberships(user_id) if departments else {}
        options = []
        for name, application in self.config["applications"].items():
            if not application.get("department"):
                if rank == application["required_rank"]:
                    options.append(name)
                continue
            if rank < application["minimum_priority_rank"]:
                continue
            group_rank = memberships.get(application["roblox_group_id"])
            if name == "The Directive" and 33089530 in memberships:
                continue
            if name == "Security Corps" and 33850667 in memberships:
                continue
            if application.get("auto_rank"):
                if group_rank is not None and group_rank != application["required_rank"]:
                    continue
            elif group_rank is not None:
                continue
            options.append(name)
        return options

    async def channel(self, item, key):
        channel = await self.bot.fetch_channel(item.snapshot[key])
        destination_guild = (
            item.snapshot.get("feedback_guild_id", item.snapshot["discord_guild_id"])
            if key == "feedback_channel_id"
            else item.snapshot["discord_guild_id"]
        )
        if not isinstance(channel, discord.TextChannel) or channel.guild.id != destination_guild:
            raise ValueError("Application channel is outside the configured server")
        member = await channel.guild.fetch_member(self.bot.user.id)
        permissions = channel.permissions_for(member)
        if not (
            permissions.view_channel
            and permissions.send_messages
            and permissions.embed_links
            and permissions.read_message_history
        ):
            raise ValueError("Application channel needs View, Send, Embed and Read Message History")
        return channel

    async def authorize(self, interaction, application_id, source):
        async with self.sessions() as session:
            item = await session.get(PromotionApplication, application_id)
        if item is None or item.state not in {"review", "denial_feedback"} or interaction.user.bot:
            raise ValueError("Application is no longer awaiting review")
        if item.state == "denial_feedback" and interaction.user.id != item.reviewer_id:
            raise PermissionError("Only the rejecting reviewer can supply the denial reason")
        if (source.guild_id, source.channel_id, source.message.id) != (
            item.snapshot["discord_guild_id"],
            item.snapshot["review_channel_id"],
            item.receipts["review"]["id"],
        ):
            raise PermissionError("Use the original review message")
        channel = await self.channel(item, "review_channel_id")
        member = await channel.guild.fetch_member(interaction.user.id)
        if not channel.permissions_for(member).view_channel:
            raise PermissionError("You no longer have access to the review channel")

    def embed(self, item, feedback_only=False):
        profile = item.snapshot.get("roblox_profile", {})
        embed = discord.Embed(
            title=f"{discord.utils.escape_markdown(profile.get('username', 'Applicant'))}'s Application",
            colour=0x5865F2,
        )
        embed.set_author(
            name=f"{application_name(item.snapshot['application'])} Application",
            icon_url=f"attachment://{application_logo(item.snapshot['application'])}",
        )
        discord_id = item.snapshot.get("discord_user_id")
        if profile.get("avatar_url"):
            embed.set_thumbnail(url=profile["avatar_url"])
        if not feedback_only:
            for question, answer in zip(
                item.snapshot["questions"], item.snapshot["answers"], strict=True
            ):
                embed.add_field(name=class_terms(question)[:256], value=answer, inline=False)
        rank = item.snapshot.get("priority_rank_at_submission", item.snapshot["required_rank"])
        role = {1: "Test subject", 3: "Class: D", 4: "Class: C", 5: "Class: B"}.get(rank, "Unknown")
        embed.title = f"{discord.utils.escape_markdown(profile.get('username', 'Applicant'))}'s Application ({role})"
        embed.add_field(
            name="Roblox Account Details",
            value=f"[Open Roblox Profile](https://www.roblox.com/users/{item.user_id}/profile)\n"
            f"Roblox ID: **{item.user_id}**\n"
            f"Discord applicant: {f'<@{discord_id}>' if discord_id else 'Not recorded'}\n"
            f"Display name: **{discord.utils.escape_markdown(profile.get('display_name', 'Unavailable'))}**\n"
            f"Account status: **{profile.get('status', 'Unavailable')}**\n"
            f"Created: **{profile.get('created', 'Unavailable')}**",
            inline=False,
        )
        if item.reviewer_id is not None:
            passed = item.snapshot.get("accepted", item.state == "passed")
            embed.add_field(
                name="Reviewed by:",
                value=f"<@{item.reviewer_id}>",
                inline=False,
            )
            if item.feedback:
                embed.add_field(name="Reviewer Feedback", value=item.feedback, inline=False)
            embed.colour = discord.Colour(0x57F287 if passed else 0xED4245)
        return embed

    async def collect_review_details(self, item):
        if "roblox_profile" in item.snapshot:
            return
        profile = await self.groups.profile(item.user_id)
        async with self.sessions.begin() as session:
            current = await session.get(PromotionApplication, item.id)
            current.snapshot = dict(current.snapshot, roblox_profile=profile)

    async def send(self, application_id, step, key):
        async with self.sessions() as session:
            item = await session.get(PromotionApplication, application_id)
        if step in item.receipts:
            return item.receipts[step].get("state") == "posted"
        department_dm = step == "feedback" and item.snapshot.get("department")
        if department_dm or step == "denial_prompt":
            user = await self.bot.fetch_user(
                item.reviewer_id if step == "denial_prompt" else item.snapshot["discord_user_id"]
            )
            channel = await user.create_dm()
        else:
            channel = await self.channel(item, key)
        async with self.sessions.begin() as session:
            current = await session.scalar(
                select(PromotionApplication)
                .where(PromotionApplication.id == application_id)
                .with_for_update()
            )
            if step in current.receipts:
                return current.receipts[step].get("state") == "posted"
            current.receipts = dict(current.receipts, **{step: {"state": "sending"}})
        try:
            if step == "denial_prompt":
                message = await channel.send(
                    "Please give the reason for denying this application.",
                    view=DenialReasonView(self, item.id),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            elif step == "feedback" and not department_dm:
                applicant_id = item.snapshot.get("discord_user_id")
                name = application_name(item.snapshot["application"])
                decision = "approved" if item.state == "passed" else "denied"
                content = f"<@{applicant_id}> Your **{name}** application has been **{decision}**."
                if decision == "denied" and item.feedback:
                    content += f"\n**Reason:** {item.feedback}"
                if name in {"Class D", "Class C", "Class B"}:
                    content += f"\nReviewed by <@{item.reviewer_id}>"
                mention_ids = list(
                    dict.fromkeys(
                        user_id
                        for user_id in (applicant_id, item.reviewer_id)
                        if user_id is not None
                    )
                )
                message = await channel.send(
                    content,
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False,
                        roles=False,
                        users=[discord.Object(id=user_id) for user_id in mention_ids],
                    ),
                )
            elif department_dm:
                name = application_name(item.snapshot["application"])
                content = (
                    f"Your **{name}** application has been accepted. Please wait for a {name} High Rank to message you with further instructions."
                    if item.state == "passed"
                    else f"Your {name} application has been denied. Please try again."
                )
                if item.state == "passed" and name == "The Directive":
                    content = (
                        "Your **The Directive** application has been accepted. Update your roles."
                    )
                message = await channel.send(
                    content, allowed_mentions=discord.AllowedMentions.none()
                )
            else:
                logo = discord.File(LOGO_DIRECTORY / application_logo(item.snapshot["application"]))
                try:
                    message = await channel.send(
                        embed=self.embed(item, step == "feedback"),
                        file=logo,
                        view=None,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                finally:
                    logo.close()
        except Exception:
            async with self.sessions.begin() as session:
                current = await session.get(PromotionApplication, application_id)
                current.receipts = dict(current.receipts, **{step: {"state": "uncertain"}})
            raise
        async with self.sessions.begin() as session:
            current = await session.get(PromotionApplication, application_id)
            current.receipts = dict(
                current.receipts, **{step: {"state": "posted", "id": message.id}}
            )
        if step == "review":
            await message.add_reaction("✅")
            await message.add_reaction("❌")
        return True

    async def reaction(self, payload):
        if str(payload.emoji) not in {"✅", "❌"} or payload.user_id == self.bot.user.id:
            return
        async with self.sessions() as session:
            item = await session.scalar(
                select(PromotionApplication)
                .where(PromotionApplication.state == "review")
                .where(
                    PromotionApplication.receipts["review"]["id"].as_string().cast(BigInteger)
                    == payload.message_id
                )
            )
        if item is None:
            return
        if (payload.guild_id, payload.channel_id) != (
            item.snapshot["discord_guild_id"],
            item.snapshot["review_channel_id"],
        ):
            return
        channel = await self.channel(item, "review_channel_id")
        member = await channel.guild.fetch_member(payload.user_id)
        if member.bot or not channel.permissions_for(member).view_channel:
            return
        if str(payload.emoji) == "❌" and not item.snapshot.get("department"):
            async with self.sessions.begin() as session:
                current = await session.scalar(
                    select(PromotionApplication)
                    .where(PromotionApplication.id == item.id)
                    .with_for_update()
                )
                if current.state != "review":
                    return
                current.state, current.reviewer_id = "denial_feedback", member.id
            await self.send(item.id, "denial_prompt", "review_channel_id")
            return
        try:
            await decide(
                self.sessions,
                item.id,
                member.id,
                payload.guild_id,
                payload.channel_id,
                payload.message_id,
                "",
                str(payload.emoji) == "✅",
            )
        except ValueError:
            return  # Another reviewer already decided this application.
        await self.process(item.id)
        await self.process(item.id)

    async def process(self, application_id):
        async with self.sessions() as session:
            item = await session.get(PromotionApplication, application_id)
        configured_groups = {self.config["roblox_group_id"]} | {
            department["roblox_group_id"]
            for department in self.config.get("department_applications", {}).values()
            if department.get("enabled") and department.get("auto_rank")
        }
        if (
            item.snapshot.get("auto_rank", True)
            and item.snapshot["roblox_group_id"] not in configured_groups
        ):
            raise ValueError("Stored application belongs to a different Roblox group")
        if item.state == "pending":
            await self.collect_review_details(item)
            if await self.send(item.id, "review", "review_channel_id"):
                await self.set_state(item.id, "review")
        elif item.state == "denial_feedback":
            await self.send(item.id, "denial_prompt", "review_channel_id")
        elif item.state in {"approved", "ranking"}:
            if not item.snapshot.get("auto_rank", True):
                await self.set_state(item.id, "passed")
                return
            if item.snapshot.get("discord_user_id") and self.bloxlink is not None:
                try:
                    linked = await self.bloxlink.lookup(item.snapshot["discord_user_id"])
                except PermissionError:
                    await self.set_state(item.id, "rank_conflict")
                    return
                if linked != item.user_id:
                    await self.set_state(item.id, "rank_conflict")
                    return
            await self.set_state(item.id, "ranking")
            try:
                groups = self.groups
                if item.snapshot["roblox_group_id"] != self.config["roblox_group_id"]:
                    groups = RobloxGroups(
                        self.http,
                        item.snapshot["roblox_group_id"],
                        os.environ["ROBLOX_OPEN_CLOUD_KEY"],
                    )
                await groups.promote(
                    item.user_id, item.snapshot["required_rank"], item.snapshot["target_rank"]
                )
            except PermissionError:
                await self.set_state(item.id, "rank_conflict")
                return
            await self.set_state(item.id, "passed")
        elif item.state in {"passed", "failed"}:
            key = "passed_channel_id" if item.state == "passed" else "failed_channel_id"
            if not await self.send(item.id, "storage", key):
                return
            feedback_required = (
                not item.snapshot.get("department")
                or item.state == "passed"
                or application_name(item.snapshot["application"]) == "The Directive"
            )
            if feedback_required and not await self.send(
                item.id, "feedback", "feedback_channel_id"
            ):
                return
            channel = await self.channel(item, "review_channel_id")
            try:
                await channel.get_partial_message(item.receipts["review"]["id"]).delete()
            except discord.NotFound:
                pass
            await self.set_state(item.id, "done")

    async def set_state(self, application_id, state):
        async with self.sessions.begin() as session:
            await session.execute(
                update(PromotionApplication)
                .where(PromotionApplication.id == application_id)
                .values(state=state)
            )

    async def run(self):
        await self.bot.wait_until_ready()
        await self.restore_reactions()
        while not self.bot.is_closed():
            try:
                async with self.sessions() as session:
                    ids = (
                        await session.scalars(
                            select(PromotionApplication.id).where(
                                PromotionApplication.state.in_(
                                    [
                                        "pending",
                                        "approved",
                                        "ranking",
                                        "passed",
                                        "failed",
                                        "denial_feedback",
                                    ]
                                )
                            )
                        )
                    ).all()
                for identity in ids:
                    try:
                        await self.process(identity)
                    except (
                        TimeoutError,
                        discord.HTTPException,
                        aiohttp.ClientError,
                        SQLAlchemyError,
                        RuntimeError,
                        ValueError,
                    ):
                        log.warning("Application %s processing paused; receipts retained", identity)
            except SQLAlchemyError:
                log.warning("Application database unavailable")
            await asyncio.sleep(10)

    async def close(self):
        drafts = list(self.drafts.values())
        for draft in drafts:
            draft.end()
        if drafts:
            await asyncio.gather(
                *(draft.task for draft in drafts if draft.task), return_exceptions=True
            )
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.http:
            await self.http.close()
