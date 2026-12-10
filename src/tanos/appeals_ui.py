"""Server appeal forms, durable review controls, and private ticket channels."""

import asyncio
import copy
import io
import json
import logging
from collections import defaultdict
from datetime import UTC
from pathlib import Path

import aiohttp
import discord

from tanos.appeal_ban_logs import ban_log_snapshot
from tanos.appeal_transcripts import capture_ticket
from tanos.appeals import AppealStore
from tanos.background_profile import public_json

log = logging.getLogger(__name__)
LABELS = {"game": "Game Ban", "discord": "Discord Ban"}


def approval_notice(kind):
    moderator = "Game" if kind == "game" else "Discord"
    return f"Please wait 24-48 hours for your unban to be processed, contact a Senior {moderator} Moderator+ if you are not unbanned within 48 hours."


def appeal_embed(row):
    data = row.snapshot
    embed = discord.Embed(
        title=f"{LABELS[row.kind]} Appeal",
        colour=0x5865F2
        if row.state == "pending"
        else 0x2ECC71
        if row.state == "approved"
        else 0xE74C3C,
    )
    for name, value in (
        ("Applicant", f"<@{row.applicant_id}>"),
        ("Discord ID", str(row.applicant_id)),
        ("Discord username", data.get("discord_username", "Not recorded")),
        (
            "Roblox username (Bloxlink)"
            if data.get("identity_status") == "linked"
            else "Roblox username (unverified)",
            data.get("username", "Unavailable"),
        ),
        ("Game or server", data.get("location", "Not supplied")),
        (
            "Ban date (log post)" if data.get("ban_log_status") == "matched" else "Ban date",
            data.get("ban_date", "Unknown"),
        ),
        ("Ban reason", data.get("ban_reason", "Unknown")),
        ("Appeal", data.get("appeal", "Not supplied")),
    ):
        embed.add_field(name=name, value=value, inline=False)
    if data.get("ban_log_url"):
        embed.add_field(
            name="Ban record", value=f"[View log entry]({data['ban_log_url']})", inline=False
        )
    if data.get("ban_log_status") in {"unavailable", "incomplete"}:
        embed.add_field(
            name="Ban log lookup",
            value="Unavailable" if data["ban_log_status"] == "unavailable" else "Incomplete",
            inline=False,
        )
    if row.state != "pending":
        embed.add_field(name="Decision", value=row.state.capitalize(), inline=False)
        embed.add_field(name="Reviewed by", value=f"<@{row.reviewer_id}>", inline=False)
        if row.state == "denied":
            embed.add_field(name="Reason", value=row.decision_reason, inline=False)
        if row.state == "approved":
            embed.add_field(name="Notes", value=approval_notice(row.kind), inline=False)
    if row.receipts.get("ticket_channel_id"):
        embed.add_field(
            name="Ticket", value=f"<#{row.receipts['ticket_channel_id']}>", inline=False
        )
    if row.receipts.get("transcript_complete") and row.receipts.get(
        "transcript_storage_channel_id"
    ):
        links = []
        for part, message_id in list(row.receipts.get("transcript_parts", {}).items())[:8]:
            url = f"https://discord.com/channels/{row.receipts['transcript_guild_id']}/{row.receipts['transcript_storage_channel_id']}/{message_id}"
            links.append(f"[Download part {part}]({url})")
        if links:
            embed.add_field(name="Transcript", value="\n".join(links), inline=False)
    embed.set_footer(text=f"Appeal {row.id}")
    return embed


class AppealForm(discord.ui.Modal):
    def __init__(self, controller, kind, applicant_id):
        super().__init__(title=f"{LABELS[kind]} Appeal", timeout=900)
        self.controller, self.kind, self.applicant_id = controller, kind, applicant_id
        self.questions = {}
        for key, label, maximum, paragraph in (
            ("username", "Your Roblox username", 20, False),
            ("location", "Which game or Discord server banned you?", 150, False),
            ("ban_date", "When were you banned? (unknown is OK)", 100, False),
            ("ban_reason", "Why were you banned?", 800, True),
            ("appeal", "Why should your ban be appealed?", 1000, True),
        ):
            field = discord.ui.TextInput(
                label=label,
                max_length=maximum,
                style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
            )
            self.questions[key] = field
            self.add_item(field)

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if interaction.user.id != self.applicant_id:
                raise ValueError("This form belongs to another user.")
            await self.controller.applicant(interaction, allow_dm=True)
            snapshot = {key: field.value.strip() for key, field in self.questions.items()}
            if any(not value for value in snapshot.values()):
                raise ValueError("Complete every field.")
            row = await self.controller.store.submit(
                interaction.user.id,
                self.kind,
                snapshot,
                self.controller.config["review_channels"][self.kind],
            )
            # Database submission is authoritative; delivery failures retry quietly.
            try:
                await self.controller.reconcile(row.id)
            except Exception:
                log.exception("Saved appeal awaiting review delivery")
            await interaction.followup.send("Your appeal has been submitted.", ephemeral=True)
        except (ValueError, discord.HTTPException) as error:
            await interaction.followup.send(
                str(error)
                if isinstance(error, ValueError)
                else "Could not verify access. Try again.",
                ephemeral=True,
            )


class AppealChoiceView(discord.ui.View):
    """Stateless DM choices restored across bot restarts."""

    def __init__(self, controller):
        super().__init__(timeout=None)
        for kind, label in LABELS.items():
            button = discord.ui.Button(
                label=label, style=discord.ButtonStyle.primary, custom_id=f"appeal:dm-choice:{kind}"
            )

            async def callback(interaction, kind=kind):
                await interaction.response.defer(thinking=True)
                try:
                    if interaction.guild_id is not None:
                        raise ValueError("Use these buttons in your DMs with TanOS.")
                    await controller.begin_conversation(interaction, kind)
                    await interaction.delete_original_response()
                except (
                    ValueError,
                    discord.HTTPException,
                    RuntimeError,
                    aiohttp.ClientError,
                    TimeoutError,
                ) as error:
                    await interaction.edit_original_response(
                        content=str(error)
                        if isinstance(error, ValueError)
                        else "Could not look up your linked account. Try again shortly."
                    )

            button.callback = callback
            self.add_item(button)


class DecisionForm(discord.ui.Modal):
    def __init__(self, controller, identifier, approved, ticket=False):
        super().__init__(title="Approve Appeal" if approved else "Deny Appeal")
        self.controller, self.identifier, self.approved = controller, identifier, approved
        self.ticket = ticket
        self.reason = discord.ui.TextInput(
            label="Decision reason", style=discord.TextStyle.paragraph, max_length=1000
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            async with self.controller.locks[self.identifier]:
                row = await self.controller.authorize(
                    interaction, self.identifier, check_message=False, ticket=self.ticket
                )
                await self.controller.store.decide(
                    row.id, interaction.user.id, self.approved, self.reason.value
                )
            await interaction.followup.send("Confirmed.", ephemeral=True)
            try:
                await self.controller.reconcile(row.id)
            except Exception:
                log.exception("Appeal decision saved; delivery will retry")
        except (ValueError, discord.HTTPException) as error:
            await interaction.followup.send(
                str(error) if isinstance(error, ValueError) else "Could not verify review access.",
                ephemeral=True,
            )


class ReviewView(discord.ui.View):
    def __init__(self, controller, identifier):
        super().__init__(timeout=None)
        self.controller, self.identifier = controller, identifier
        for label, style, action in (
            ("Approve", discord.ButtonStyle.success, "approve"),
            ("Deny", discord.ButtonStyle.danger, "deny"),
            ("Open Ticket", discord.ButtonStyle.primary, "ticket"),
        ):
            button = discord.ui.Button(
                label=label, style=style, custom_id=f"appeal:{identifier}:{action}"
            )

            async def callback(interaction, action=action):
                try:
                    if action == "approve":
                        await controller.approve(interaction, identifier)
                        return
                    await controller.authorize(interaction, identifier)
                    if action == "ticket":
                        await interaction.response.defer(ephemeral=True, thinking=True)
                        channel = await controller.ticket(identifier, interaction.user.id)
                        await interaction.followup.send(f"Ticket: <#{channel.id}>", ephemeral=True)
                    else:
                        await interaction.response.send_modal(
                            DecisionForm(controller, identifier, False)
                        )
                except (ValueError, discord.HTTPException) as error:
                    message = (
                        str(error)
                        if isinstance(error, ValueError)
                        else "Could not complete this action. Check TanOS's channel permissions."
                    )
                    if interaction.response.is_done():
                        await interaction.followup.send(message, ephemeral=True)
                    else:
                        await interaction.response.send_message(message, ephemeral=True)

            button.callback = callback
            self.add_item(button)


class TicketReviewView(discord.ui.View):
    def __init__(self, controller, identifier):
        super().__init__(timeout=None)
        for approved in (True, False):
            button = discord.ui.Button(
                label="Approve" if approved else "Deny",
                style=discord.ButtonStyle.success if approved else discord.ButtonStyle.danger,
                custom_id=f"appeal-ticket:{identifier}:{'approve' if approved else 'deny'}",
            )

            async def callback(interaction, approved=approved):
                try:
                    if approved:
                        await controller.approve(interaction, identifier, ticket=True)
                        return
                    await controller.authorize(interaction, identifier, ticket=True)
                    await interaction.response.send_modal(
                        DecisionForm(controller, identifier, approved, ticket=True)
                    )
                except (ValueError, discord.HTTPException) as error:
                    text = (
                        str(error)
                        if isinstance(error, ValueError)
                        else "Could not verify review access."
                    )
                    if interaction.response.is_done():
                        await interaction.followup.send(text, ephemeral=True)
                    else:
                        await interaction.response.send_message(text, ephemeral=True)

            button.callback = callback
            self.add_item(button)


class Appeals:
    def __init__(self, bot):
        self.bot = bot
        self.config = json.loads(Path("config/appeals.json").read_text(encoding="utf-8"))
        self.store = AppealStore(bot.databases.primary_sessions)
        self.locks = defaultdict(asyncio.Lock)
        self.draft_locks = defaultdict(asyncio.Lock)
        self.task = None

    async def approve(self, interaction, identifier, ticket=False):
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.locks[identifier]:
            row = await self.authorize(interaction, identifier, ticket=ticket)
            await self.store.decide(row.id, interaction.user.id, True)
        await interaction.followup.send("Confirmed.", ephemeral=True)
        try:
            await self.reconcile(row.id)
        except Exception:
            log.exception("Appeal approved; delivery will retry")

    async def channel(self, identifier):
        channel = await self.bot.fetch_channel(identifier)
        if channel.guild.id != self.config["guild_id"]:
            raise ValueError("Appeal channel belongs to a different server.")
        return channel

    async def applicant(self, interaction, allow_dm=False):
        in_dm = interaction.guild_id is None and allow_dm
        if (
            not self.config["enabled"]
            or interaction.user.bot
            or (not in_dm and interaction.guild_id != self.config["guild_id"])
        ):
            raise ValueError("Use /appeal in the appeals server.")
        guild = interaction.guild
        if in_dm:
            guild = self.bot.get_guild(self.config["guild_id"]) or await self.bot.fetch_guild(
                self.config["guild_id"]
            )
        member = await guild.fetch_member(interaction.user.id)
        if member.bot:
            raise ValueError("Only human members can submit appeals.")
        return member

    async def authorize(self, interaction, identifier, check_message=True, ticket=False):
        member = await self.applicant(interaction)
        row = await self.store.get(identifier)
        if row is None or row.state != "pending":
            raise ValueError("This appeal has already been reviewed or is unavailable.")
        if row.applicant_id == member.id:
            raise ValueError("You cannot review your own appeal.")
        channel = await self.channel(row.review_channel_id)
        if not channel.permissions_for(member).view_channel:
            raise ValueError("You need access to this appeal's review channel.")
        expected_channel = row.receipts.get("ticket_channel_id") if ticket else channel.id
        expected_message = (
            row.receipts.get("ticket_controls_message_id") if ticket else row.review_message_id
        )
        if interaction.channel_id != expected_channel:
            raise ValueError("Use the original appeal or ticket controls.")
        if check_message and (
            interaction.message is None or interaction.message.id != expected_message
        ):
            raise ValueError("Use the original appeal review message.")
        return row

    async def appeal(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.applicant(interaction)
            await interaction.user.send(
                "What are you appealing?",
                view=AppealChoiceView(self),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await interaction.followup.send("Check your DMs to start your appeal.", ephemeral=True)
        except ValueError as error:
            await interaction.followup.send(str(error), ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "I couldn't send you a DM. Enable direct messages from this server, then run /appeal again.",
                ephemeral=True,
            )
        except discord.HTTPException:
            await interaction.followup.send(
                "Could not send the appeal prompt. Try again.", ephemeral=True
            )

    async def identity(self, user):
        snapshot = {
            "discord_user_id": user.id,
            "discord_username": user.name,
            "username": "No linked account found",
            "identity_status": "unverified",
            "location": "Not specified",
            "ban_date": "Unknown",
        }
        link = self.bot.promotions.bloxlink
        if link is None:
            raise RuntimeError("Bloxlink is unavailable")
        try:
            roblox_id = await link.lookup(user.id)
        except PermissionError:
            return snapshot
        profile = await public_json(
            self.bot.promotions.http, f"https://users.roblox.com/v1/users/{roblox_id}"
        )
        if (
            not profile
            or profile.get("id") != roblox_id
            or not isinstance(profile.get("name"), str)
        ):
            raise RuntimeError("Roblox profile unavailable")
        snapshot.update(
            roblox_user_id=roblox_id, username=profile["name"], identity_status="linked"
        )
        return snapshot

    async def prompt(self, draft, channel):
        question = (
            "Why were you banned?"
            if draft.stage == "ban_reason"
            else "Why should your ban be appealed?"
        )
        message = await channel.send(question, allowed_mentions=discord.AllowedMentions.none())
        await self.store.set_prompt(draft.applicant_id, message.id)

    async def begin_conversation(self, interaction, kind):
        if interaction.guild_id is not None:
            raise ValueError("Use these buttons in your DMs with TanOS.")
        async with self.draft_locks[interaction.user.id]:
            await self.applicant(interaction, allow_dm=True)
            if self.bot.proposal_sessions.get(interaction.user.id):
                raise ValueError(
                    "Finish your current proposal conversation before starting an appeal."
                )
            draft = await self.store.draft(interaction.user.id)
            if draft is None:
                snapshot = await self.identity(interaction.user)
                if kind == "game" and self.config.get("game_ban_log"):
                    snapshot.update(
                        await ban_log_snapshot(
                            self.bot, self.config["game_ban_log"], interaction.user.id, snapshot
                        )
                    )
            else:
                snapshot = draft.snapshot
            draft = await self.store.begin_draft(
                interaction.user.id, kind, snapshot, interaction.channel_id
            )
            await self.prompt(draft, interaction.channel)

    async def receive_message(self, message):
        if message.guild is not None or message.author.bot:
            return False
        async with self.draft_locks[message.author.id]:
            draft = await self.store.draft(message.author.id)
            if draft is None or draft.dm_channel_id != message.channel.id:
                return False
            if message.id <= max(draft.last_message_id, draft.prompt_message_id or 0):
                return True
            text = message.content.strip()
            if text.casefold() == "cancel":
                await self.store.cancel_draft(message.author.id)
                await message.channel.send("Your appeal has been cancelled.")
                return True
            try:
                guild = self.bot.get_guild(self.config["guild_id"]) or await self.bot.fetch_guild(
                    self.config["guild_id"]
                )
                await guild.fetch_member(message.author.id)
            except discord.HTTPException:
                await message.channel.send("You must still be in the appeals server to continue.")
                return True
            if draft.prompt_message_id is None:
                await self.prompt(draft, message.channel)
                return True
            try:
                row = await self.store.answer(
                    message.author.id, message.id, text, self.config["review_channels"]
                )
            except ValueError as error:
                await message.channel.send(str(error))
                return True
            if row is not None:
                try:
                    await self.reconcile(row.id)
                except Exception:
                    log.exception("Conversation appeal saved; delivery will retry")
                await message.channel.send("Your appeal has been submitted.")
            else:
                updated = await self.store.draft(message.author.id)
                if updated and updated.prompt_message_id is None:
                    await self.prompt(updated, message.channel)
            return True

    async def status(self, interaction: discord.Interaction):
        try:
            await self.applicant(interaction)
            await interaction.response.defer(ephemeral=True)
            rows = await self.store.for_user(interaction.user.id)
            text = "\n".join(
                f"**{LABELS[r.kind]}:** {r.state.capitalize()}"
                + (
                    f"\nReason: {r.decision_reason}"
                    if r.state == "denied" and r.decision_reason
                    else ""
                )
                for r in rows
            )
            await interaction.followup.send(
                text[:1900] or "You have no appeals.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (ValueError, discord.HTTPException):
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Use this command in the appeals server.", ephemeral=True
                )

    async def existing_message(self, channel, row):
        after = (
            row.created_at.replace(tzinfo=UTC) if row.created_at.tzinfo is None else row.created_at
        )
        async for message in channel.history(limit=None, after=after):
            if message.author.id == self.bot.user.id and (
                str(getattr(message, "nonce", "")) == row.id.hex[:25]
                or any(e.footer.text == f"Appeal {row.id}" for e in message.embeds)
            ):
                return message
        return None

    async def ensure_ticket_controls(self, row):
        ticket = await self.channel(row.receipts["ticket_channel_id"])
        if getattr(ticket, "topic", None) != f"TanOS appeal {row.id}":
            raise ValueError("Ticket identity could not be verified.")
        message = None
        if row.receipts.get("ticket_controls_message_id"):
            try:
                message = await ticket.fetch_message(row.receipts["ticket_controls_message_id"])
            except discord.NotFound:
                pass
        if message is None:
            message = await self.existing_message(ticket, row)
        if message is None:
            message = await ticket.send(
                embed=appeal_embed(row),
                view=TicketReviewView(self, row.id),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await message.edit(view=TicketReviewView(self, row.id))
        await self.store.patch(row.id, receipts={"ticket_controls_message_id": message.id})
        self.bot.add_view(TicketReviewView(self, row.id), message_id=message.id)

    async def transcript_part(self, storage, row, marker):
        after = (
            row.created_at.replace(tzinfo=UTC) if row.created_at.tzinfo is None else row.created_at
        )
        async for message in storage.history(limit=None, after=after):
            if (
                message.author.id == self.bot.user.id
                and message.attachments
                and any(e.footer.text == marker for e in message.embeds)
            ):
                return message
        return None

    async def verify_archives(self, storage, row):
        parts = row.receipts.get("transcript_parts") or {}
        if not row.receipts.get("transcript_complete") or not parts:
            return False
        for identifier in parts.values():
            try:
                message = await storage.fetch_message(identifier)
            except discord.NotFound:
                return False
            if message.author.id != self.bot.user.id or not message.attachments:
                return False
        return True

    async def save_transcript(self, row, storage):
        try:
            ticket = await self.channel(row.receipts["ticket_channel_id"])
        except discord.NotFound:
            if await self.verify_archives(storage, row):
                await self.store.patch(row.id, receipts={"ticket_deleted": True})
                return None
            raise ValueError(
                "Ticket missing before transcript confirmation; appeal request retained."
            ) from None
        if getattr(ticket, "topic", None) != f"TanOS appeal {row.id}":
            raise ValueError("Ticket identity could not be verified; nothing was deleted.")
        overwrites = {target: copy.copy(value) for target, value in ticket.overwrites.items()}
        for target, value in overwrites.items():
            if target.id != self.bot.user.id:
                value.send_messages = False
                value.send_messages_in_threads = False
                value.create_public_threads = False
                value.create_private_threads = False
        await ticket.edit(overwrites=overwrites, reason="Appeal decided; saving final transcript")
        newest = [message async for message in ticket.history(limit=1)]
        latest = newest[0].id if newest else 0
        if row.receipts.get("transcript_cutoff") == latest and await self.verify_archives(
            storage, row
        ):
            return ticket
        maximum = storage.guild.filesize_limit - 65536
        cutoff, archives = await asyncio.wait_for(capture_ticket(ticket, row, maximum), timeout=180)
        parts = (
            dict(row.receipts.get("transcript_parts") or {})
            if row.receipts.get("transcript_cutoff") == cutoff
            else {}
        )
        await self.store.patch(
            row.id,
            receipts={
                "transcript_cutoff": cutoff,
                "transcript_complete": False,
                "transcript_parts": parts,
            },
        )
        for index, (filename, body) in enumerate(archives, 1):
            marker = f"Appeal {row.id} transcript {cutoff} part {index}/{len(archives)}"
            message = None
            if parts.get(str(index)):
                try:
                    message = await storage.fetch_message(parts[str(index)])
                    if not message.attachments:
                        message = None
                except discord.NotFound:
                    pass
            if message is None:
                message = await self.transcript_part(storage, row, marker)
            if message is None:
                embed = discord.Embed(
                    title=f"{LABELS[row.kind]} Appeal Transcript",
                    description=f"{row.state.capitalize()} - Part {index} of {len(archives)}",
                )
                embed.set_footer(text=marker)
                message = await storage.send(
                    embed=embed,
                    file=discord.File(io.BytesIO(body), filename=filename),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            parts[str(index)] = message.id
            await self.store.patch(row.id, receipts={"transcript_parts": dict(parts)})
        await self.store.patch(
            row.id,
            receipts={
                "transcript_complete": True,
                "transcript_storage_channel_id": storage.id,
                "transcript_guild_id": storage.guild.id,
            },
        )
        return ticket

    def storage_id(self, row):
        pinned = row.receipts.get("decision_storage_channel_id") or row.receipts.get(
            "transcript_storage_channel_id"
        )
        if pinned:
            return pinned
        if row.receipts.get("stored_message_id") or row.receipts.get("transcript_parts"):
            return self.config["storage_channel_id"]
        return self.config.get("storage_channels", {}).get(
            row.kind, self.config["storage_channel_id"]
        )

    async def reconcile(self, identifier):
        async with self.locks[identifier]:
            row = await self.store.get(identifier)
            review = await self.channel(row.review_channel_id)
            if row.state == "pending":
                if row.review_message_id:
                    try:
                        message = await review.fetch_message(row.review_message_id)
                    except discord.NotFound:
                        message = None
                else:
                    message = await self.existing_message(review, row)
                if message is None:
                    message = await review.send(
                        embed=appeal_embed(row),
                        view=ReviewView(self, row.id),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                await self.store.patch(row.id, review_message_id=message.id)
                self.bot.add_view(ReviewView(self, row.id), message_id=message.id)
                if row.receipts.get("ticket_channel_id"):
                    await self.ensure_ticket_controls(row)
                return
            storage_id = self.storage_id(row)
            await self.store.patch(row.id, receipts={"decision_storage_channel_id": storage_id})
            storage = await self.channel(storage_id)
            ticket = (
                await self.save_transcript(row, storage)
                if row.receipts.get("ticket_channel_id")
                else None
            )
            row = await self.store.get(row.id)
            if not row.receipts.get("stored_message_id"):
                message = await self.existing_message(storage, row)
                if message is None:
                    message = await storage.send(
                        embed=appeal_embed(row), allowed_mentions=discord.AllowedMentions.none()
                    )
                await self.store.patch(row.id, receipts={"stored_message_id": message.id})
            elif row.receipts.get("transcript_complete"):
                message = await storage.fetch_message(row.receipts["stored_message_id"])
                await message.edit(embed=appeal_embed(row))
            if ticket is not None:
                newest = [m async for m in ticket.history(limit=1)]
                if newest and newest[0].id != (await self.store.get(row.id)).receipts.get(
                    "transcript_cutoff"
                ):
                    raise ValueError(
                        "New ticket messages arrived; refreshing transcript before deletion."
                    )
                await ticket.delete(reason=f"Appeal {row.id} decided and transcript stored")
                await self.store.patch(row.id, receipts={"ticket_deleted": True})
            # Preserve the review record until storage has been confirmed.
            if row.review_message_id:
                try:
                    message = await review.fetch_message(row.review_message_id)
                    await message.delete()
                except discord.NotFound:
                    pass
            if not row.receipts.get("notification"):
                try:
                    user = await self.bot.fetch_user(row.applicant_id)
                    dm = await user.create_dm()
                    message = await self.existing_message(dm, row)
                    notification = "sent"
                    if message is None and row.receipts.get("dm_send_started"):
                        notification = "unconfirmed"
                    elif message is None:
                        note = discord.Embed(
                            title=f"{LABELS[row.kind]} Appeal Decision",
                            description="**Approved**\n\n" + approval_notice(row.kind)
                            if row.state == "approved"
                            else f"Your {LABELS[row.kind].lower()} appeal has been **denied**.\n\n**Reason:** {row.decision_reason}",
                        )
                        if row.state == "denied":
                            note.set_footer(text="You may retry in 7 days")
                        await self.store.patch(row.id, receipts={"dm_send_started": True})
                        await dm.send(
                            embed=note,
                            nonce=row.id.hex[:25],
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                except discord.Forbidden:
                    notification = "unavailable"
                await self.store.patch(row.id, receipts={"notification": notification})
            await self.store.patch(row.id, delivered=True)

    async def ticket(self, identifier, reviewer_id):
        async with self.locks[identifier]:
            row = await self.store.get(identifier)
            if row.state != "pending":
                raise ValueError("This appeal has already been reviewed.")
            review = await self.channel(row.review_channel_id)
            member = await review.guild.fetch_member(reviewer_id)
            if (
                member.bot
                or member.id == row.applicant_id
                or not review.permissions_for(member).view_channel
            ):
                raise ValueError("You need access to the relevant review channel.")
            channels = await review.guild.fetch_channels()
            marker = f"TanOS appeal {row.id}"
            existing = next((c for c in channels if getattr(c, "topic", None) == marker), None)
            if existing:
                await self.store.patch(
                    row.id, receipts={"ticket_channel_id": existing.id, "ticket_state": "created"}
                )
                return existing
            if (
                row.receipts.get("ticket_channel_id")
                or row.receipts.get("ticket_state") == "creating"
            ):
                raise ValueError(
                    "A ticket was already created or its creation is awaiting verification. Contact an administrator."
                )
            category = await self.channel(self.config["ticket_category_id"])
            if not isinstance(category, discord.CategoryChannel):
                raise ValueError("The ticket category is unavailable.")  # noqa: TRY004
            applicant = await review.guild.fetch_member(row.applicant_id)
            bot_member = await review.guild.fetch_member(self.bot.user.id)
            # Keep explicit review denials; do not inherit broader category access.
            overwrites = review.overwrites.copy()
            overwrites[review.guild.default_role] = discord.PermissionOverwrite(view_channel=False)
            for overwrite in overwrites.values():
                if overwrite.view_channel is True:
                    overwrite.send_messages = True
                    overwrite.read_message_history = True
            conversation = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )
            overwrites[applicant] = conversation
            overwrites[member] = conversation
            overwrites[bot_member] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                embed_links=True,
            )
            number = await self.store.reserve_ticket(row.id)
            await self.store.patch(row.id, receipts={"ticket_state": "creating"})
            prefix = (
                "active-game-ban-ticket" if row.kind == "game" else "active-discord-game-ban-ticket"
            )
            try:
                channel = await review.guild.create_text_channel(
                    f"{prefix}-{number:04d}",
                    category=category,
                    topic=marker,
                    overwrites=overwrites,
                    reason=f"Appeal ticket opened by {reviewer_id}",
                )
            except discord.Forbidden:
                await self.store.patch(row.id, receipts={"ticket_state": "retryable"})
                raise
            await self.store.patch(
                row.id, receipts={"ticket_channel_id": channel.id, "ticket_state": "created"}
            )
            row = await self.store.get(row.id)
            welcome = await channel.send(
                content=f"<@{row.applicant_id}>",
                embed=appeal_embed(row),
                view=TicketReviewView(self, row.id),
                allowed_mentions=discord.AllowedMentions(
                    users=[discord.Object(id=row.applicant_id)]
                ),
            )
            await self.store.patch(row.id, receipts={"ticket_controls_message_id": welcome.id})
            message = await review.fetch_message(row.review_message_id)
            await message.edit(embed=appeal_embed(row), view=ReviewView(self, row.id))
            return channel

    async def start(self):
        self.bot.add_view(AppealChoiceView(self))
        for row in await self.store.pending():
            if row.receipts.get("ticket_controls_message_id"):
                self.bot.add_view(
                    TicketReviewView(self, row.id),
                    message_id=row.receipts["ticket_controls_message_id"],
                )
            if row.review_message_id:
                self.bot.add_view(ReviewView(self, row.id), message_id=row.review_message_id)
        self.task = asyncio.create_task(self.run())

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                for row in await self.store.work():
                    try:
                        await self.reconcile(row.id)
                    except Exception:
                        log.exception("Appeal delivery waiting for retry: %s", row.id)
            except Exception:
                log.exception("Appeal reconciliation paused")
            await asyncio.sleep(60)

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
