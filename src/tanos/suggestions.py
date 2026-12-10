import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import discord
from sqlalchemy import BigInteger, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from tanos.models import Suggestion
from tanos.proposal_display import LOGO_DIRECTORY

log = logging.getLogger(__name__)


def load_config(path="config/suggestions.json"):
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("kind") == "bug":
        config.setdefault("yes_emoji_id", 1)
        config.setdefault("no_emoji_id", 1)
        config.setdefault("threshold", 1)
    for key in (
        "community_guild_id",
        "suggestion_channel_id",
        "dev_guild_id",
        "review_channel_id",
        "featured_channel_id",
        "yes_emoji_id",
        "no_emoji_id",
        "threshold",
    ):
        if type(config[key]) is not int or config[key] <= 0:
            raise ValueError(f"Suggestions: {key} must be a positive integer")
    if config["community_guild_id"] == config["dev_guild_id"]:
        raise ValueError("Suggestion developer and community servers must be separate")
    if (
        len(
            {
                config[k]
                for k in ("suggestion_channel_id", "review_channel_id", "featured_channel_id")
            }
        )
        != 3
    ):
        raise ValueError("Suggestion channels must be distinct")
    if any(type(role) is not int or role <= 0 for role in config["review_role_ids"]):
        raise ValueError("Suggestion reviewer roles must be positive IDs")
    if config["enabled"] and not config["review_role_ids"]:
        raise ValueError("Enabled suggestion workflow needs reviewer roles")
    return config


def source_url(snapshot, message_id):
    return f"https://discord.com/channels/{snapshot['community_guild_id']}/{snapshot['suggestion_channel_id']}/{message_id}"


def suggestion_files():
    return [discord.File(LOGO_DIRECTORY / "monarch.png", filename="monarch.png")]


def suggestion_embed(item, featured=False):
    data = item.snapshot
    bug = data.get("kind") == "bug"
    completed = featured or bool(item.response)
    result = data.get("decision", "approved")
    colour = (
        (0x57F287 if result in {"approved", "fixed"} else 0xED4245)
        if completed
        else (0xED4245 if bug else 0x5865F2)
    )
    reply = item.response if completed else ""
    body_limit = min(3800, max(900, 5000 - len(reply)))
    body = data["body"] or "Attachment suggestion"
    if len(body) > body_limit:
        body = body[: body_limit - 1] + "…"
    embed = discord.Embed(
        title=("✅ BUG FIXED" if completed else "BUG REPORT") if bug else "SUGGESTION",
        colour=colour,
        description=f"{body}\n\n[↗ Jump to {'report' if bug else 'suggestion'}]({source_url(data, item.message_id)})",
    )
    logo = "attachment://monarch.png"
    embed.set_author(
        name="[:] MONARCH CORPORATION - bug-reports" if bug else "[:] MONARCH CORPORATION",
        icon_url=logo,
    )
    embed.set_thumbnail(url=logo)
    embed.add_field(
        name="REPORTED BY" if bug else "SUGGESTED BY", value=f"<@{data['author_id']}>", inline=False
    )
    if completed:
        if bug:
            embed.add_field(name="FIXED BY", value=f"<@{item.reviewer_id}>", inline=False)
        for index in range(0, len(reply), 1000):
            embed.add_field(
                name="DEVELOPER RESPONSE" if index == 0 else "\u200b",
                value=reply[index : index + 1000],
                inline=False,
            )
        if not bug:
            embed.add_field(
                name="RESULT",
                value="<:approved:1280928878369439807> Fixed"
                if bug
                else "<:approved:1280928878369439807> Approved"
                if result == "approved"
                else "❌ Denied",
                inline=False,
            )
    attachments = data["attachments"]
    image = next(
        (
            url
            for url in attachments
            if urlsplit(url).path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
        ),
        None,
    )
    if image:
        embed.set_image(url=image)
    others = [url for url in attachments if url != image]
    if others:
        embed.add_field(name="ATTACHMENTS", value="\n".join(others)[:500], inline=False)
    created = getattr(item, "created_at", None) or datetime.now(UTC)
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    embed.set_footer(
        text=f"[:] MONARCH CORPORATION • {created.astimezone(UTC).strftime('%m/%d/%Y %I:%M %p UTC')}",
        icon_url=logo,
    )
    if len(embed) > 5900:
        body = body[: max(1, len(body) - (len(embed) - 5900) - 1)] + "…"
        embed.description = f"{body}\n\n[↗ Jump to {'report' if bug else 'suggestion'}]({source_url(data, item.message_id)})"
    return [embed]


async def claim(sessions, message_id, expected, claimed):
    async with sessions.begin() as session:
        return bool(
            await session.scalar(
                update(Suggestion)
                .where(Suggestion.message_id == message_id, Suggestion.state == expected)
                .values(state=claimed)
                .returning(Suggestion.message_id)
            )
        )


async def save_response(
    sessions,
    message_id,
    actor_id,
    roles,
    guild_id,
    channel_id,
    review_message_id,
    response,
    decision="approved",
    reviewer_label="Developer",
):
    if decision not in {"approved", "denied", "fixed"}:
        raise ValueError("Choose Approved or Denied")
    response = response.strip()
    if not 1 <= len(response) <= 4000:
        raise ValueError("Response must contain 1–4000 characters")
    async with sessions.begin() as session:
        item = await session.scalar(
            select(Suggestion).where(Suggestion.message_id == message_id).with_for_update()
        )
        if item is None:
            raise ValueError("Suggestion is unavailable")
        data = item.snapshot
        if (data.get("kind") == "bug") != (decision == "fixed"):
            raise ValueError(
                "Bug reports need a fixed response; suggestions need Approved or Denied"
            )
        if (
            guild_id != data["dev_guild_id"]
            or channel_id != data["review_channel_id"]
            or review_message_id != item.review_message_id
        ):
            raise PermissionError("Respond using the original developer review message")
        if not set(data["review_role_ids"]) & roles:
            raise PermissionError("Your current roles do not allow suggestion review")
        if item.state != "review":
            raise ValueError(
                "This suggestion has already been responded to or needs delivery review"
            )
        item.snapshot = dict(data, decision=decision, reviewer_label=reviewer_label[:80])
        item.response, item.reviewer_id, item.state = response, actor_id, "response_ready"


class ResponseModal(discord.ui.Modal, title="Respond to suggestion"):
    response_text = discord.ui.TextInput(
        label="Developer response", style=discord.TextStyle.paragraph, max_length=4000
    )

    def __init__(self, controller, message_id, source, decision):
        super().__init__(
            timeout=600,
            title="Respond to bug report" if decision == "fixed" else "Respond to suggestion",
        )
        self.controller, self.message_id, self.source = controller, message_id, source
        self.decision = decision

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if interaction.user.id != self.source.user.id:
                raise PermissionError("This response form belongs to another developer")
            member = await interaction.guild.fetch_member(interaction.user.id)
            await save_response(
                self.controller.sessions,
                self.message_id,
                member.id,
                {role.id for role in member.roles},
                interaction.guild_id,
                self.source.channel_id,
                self.source.message.id,
                str(self.response_text),
                decision=self.decision,
                reviewer_label=discord.utils.escape_markdown(member.top_role.name),
            )
            await self.controller.deliver(self.message_id, featured=True)
            await self.controller.update_view(self.message_id)
            async with self.controller.sessions() as session:
                item = await session.get(Suggestion, self.message_id)
            reply = (
                (
                    "Response posted to Fixed Bugs."
                    if item.snapshot.get("kind") == "bug"
                    else "Response posted to featured suggestions."
                )
                if item.state == "published"
                else "Response saved. Delivery is pending or needs review; do not post a duplicate."
            )
        except (PermissionError, ValueError) as error:
            reply = str(error)
        except (discord.HTTPException, SQLAlchemyError):
            reply = "Response could not be confirmed. Saved delivery records are retained; do not duplicate the response."
        await interaction.followup.send(reply, ephemeral=True)


class ReviewView(discord.ui.View):
    def __init__(self, controller, message_id, disabled=False):
        super().__init__(timeout=None)
        self.controller, self.message_id = controller, message_id
        button = discord.ui.Button(
            label=(
                "Mark as Fixed" if controller.config.get("kind") == "bug" else "Developer Feedback"
            )
            if not disabled
            else "Feedback submitted",
            custom_id=f"tanos:suggestion:{message_id}",
            style=discord.ButtonStyle.success
            if controller.config.get("kind") == "bug"
            else discord.ButtonStyle.primary,
            disabled=disabled,
        )
        button.callback = self.respond
        self.add_item(button)

    async def respond(self, interaction):
        try:
            async with self.controller.sessions() as session:
                item = await session.get(Suggestion, self.message_id)
            if item is None or item.state != "review":
                raise ValueError("This suggestion is not awaiting a response")
            if (
                interaction.guild_id != item.snapshot["dev_guild_id"]
                or interaction.channel_id != item.snapshot["review_channel_id"]
                or interaction.message.id != item.review_message_id
            ):
                raise PermissionError("Use the original developer review message")
            member = await interaction.guild.fetch_member(interaction.user.id)
            if member.bot or not {role.id for role in member.roles} & set(
                item.snapshot["review_role_ids"]
            ):
                raise PermissionError("Only configured developer roles can respond")
            if item.snapshot.get("kind") == "bug":
                await interaction.response.send_modal(
                    ResponseModal(self.controller, self.message_id, interaction, "fixed")
                )
                return
            await interaction.response.send_message(
                "Choose the result, then enter your feedback.",
                view=FeedbackChoice(self.controller, self.message_id, interaction),
                ephemeral=True,
            )
        except (PermissionError, ValueError) as error:
            await interaction.response.send_message(str(error), ephemeral=True)
        except (discord.HTTPException, SQLAlchemyError):
            await interaction.response.send_message(
                "Cannot verify developer access; try again later.", ephemeral=True
            )


class FeedbackChoice(discord.ui.View):
    def __init__(self, controller, message_id, source):
        super().__init__(timeout=300)
        self.controller, self.message_id, self.source = controller, message_id, source

    @discord.ui.select(
        placeholder="Choose result",
        options=[
            discord.SelectOption(label="Approved", value="approved"),
            discord.SelectOption(label="Denied", value="denied"),
        ],
    )
    async def choose(self, interaction, select):
        if interaction.user.id != self.source.user.id:
            await interaction.response.send_message(
                "This feedback prompt belongs to another developer.", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            ResponseModal(self.controller, self.message_id, self.source, select.values[0])
        )
        self.stop()


class SuggestionController:
    def __init__(self, bot, config_path="config/suggestions.json"):
        self.bot = bot
        self.config = load_config(config_path)
        self.sessions = bot.databases.primary_sessions
        self.task = None
        self.lock = asyncio.Lock()

    async def channel(self, data, featured=False, source=False):
        key = (
            "suggestion_channel_id"
            if source
            else ("featured_channel_id" if featured else "review_channel_id")
        )
        guild_key = "community_guild_id" if source or featured else "dev_guild_id"
        channel = await self.bot.fetch_channel(data[key])
        if not isinstance(channel, discord.TextChannel) or channel.guild.id != data[guild_key]:
            raise ValueError("Suggestion channel does not belong to its configured server")
        member = await channel.guild.fetch_member(self.bot.user.id)
        access = channel.permissions_for(member)
        if not access.view_channel or not access.read_message_history:
            raise ValueError("Suggestion channels need View Channel and Read Message History")
        if not source and not (access.send_messages and access.embed_links and access.attach_files):
            raise ValueError(
                "Suggestion destinations need Send Messages, Embed Links and Attach Files"
            )
        return channel

    async def on_message(self, message):
        config = self.config
        if (
            not config["enabled"]
            or message.author.bot
            or message.guild is None
            or message.guild.id != config["community_guild_id"]
            or message.channel.id != config["suggestion_channel_id"]
        ):
            return
        attachments = [attachment.url for attachment in message.attachments][:5]
        if not message.content.strip() and not attachments:
            return
        data = dict(
            config,
            author_id=message.author.id,
            body=message.content[:4000],
            attachments=attachments,
            yes_count=0,
        )
        async with self.sessions.begin() as session:
            await session.execute(
                insert(Suggestion)
                .values(
                    message_id=message.id,
                    snapshot=data,
                    state="pending" if config.get("kind") == "bug" else "collecting",
                )
                .on_conflict_do_nothing(index_elements=["message_id"])
            )
        try:
            await self.seed(message, data)
        except discord.HTTPException:
            log.warning("Acknowledgement reactions could not be added to report %s", message.id)
        if config.get("kind") == "bug":
            await self.deliver(message.id)

    async def seed(self, message, data):
        if data.get("kind") == "bug":
            emoji = data["acknowledgement_emoji"]
            if not any(str(r.emoji) == emoji and r.me for r in message.reactions):
                await message.add_reaction(emoji)
            return
        for name in ("yes", "no"):
            identifier = data[f"{name}_emoji_id"]
            if not any(
                getattr(r.emoji, "id", None) == identifier and r.me for r in message.reactions
            ):
                await message.add_reaction(discord.PartialEmoji(name=name, id=identifier))

    async def reaction(self, payload):
        if (
            self.config["enabled"]
            and self.config.get("kind") != "bug"
            and payload.guild_id == self.config["community_guild_id"]
            and payload.channel_id == self.config["suggestion_channel_id"]
            and payload.emoji.id == self.config["yes_emoji_id"]
        ):
            async with self.lock:
                await self.collect(payload.message_id)

    async def collect(self, message_id):
        async with self.sessions() as session:
            item = await session.get(Suggestion, message_id)
        if item is None or item.state != "collecting":
            return
        try:
            channel = await self.channel(item.snapshot, source=True)
            message = await channel.fetch_message(message_id)
        except discord.NotFound:
            await claim(self.sessions, message_id, "collecting", "source_missing")
            return
        await self.seed(message, item.snapshot)
        reaction = next(
            (
                r
                for r in message.reactions
                if getattr(r.emoji, "id", None) == item.snapshot["yes_emoji_id"]
            ),
            None,
        )
        if reaction is None:
            return
        voters = {user.id async for user in reaction.users(limit=None) if not user.bot}
        threshold = self.config["threshold"]
        if len(voters) < threshold:
            return
        async with self.sessions.begin() as session:
            current = await session.scalar(
                select(Suggestion).where(Suggestion.message_id == message_id).with_for_update()
            )
            if current.state != "collecting":
                return
            current.snapshot = dict(
                current.snapshot,
                body=message.content[:4000],
                attachments=[a.url for a in message.attachments][:5],
                yes_count=len(voters),
                threshold=threshold,
            )
            current.state = "pending"
        await self.deliver(message_id)

    async def deliver(self, message_id, featured=False):
        expected, sending, success, uncertain = (
            ("response_ready", "responding", "published", "response_uncertain")
            if featured
            else ("pending", "sending", "review", "review_uncertain")
        )
        async with self.sessions() as session:
            item = await session.get(Suggestion, message_id)
        if item is None or item.state != expected:
            return
        channel = await self.channel(item.snapshot, featured=featured)
        files = suggestion_files()
        if not await claim(self.sessions, message_id, expected, sending):
            for file in files:
                file.close()
            return
        try:
            message = await channel.send(
                embeds=suggestion_embed(item, featured),
                files=files,
                view=None if featured else ReviewView(self, message_id),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            await claim(self.sessions, message_id, sending, uncertain)
            raise
        finally:
            for file in files:
                file.close()
        async with self.sessions.begin() as session:
            field = "featured_message_id" if featured else "review_message_id"
            await session.execute(
                update(Suggestion)
                .where(Suggestion.message_id == message_id, Suggestion.state == sending)
                .values(state=success, **{field: message.id})
            )
        if not featured:
            self.bot.add_view(ReviewView(self, message_id), message_id=message.id)
            await self.mark_forwarded(message_id)

    async def mark_forwarded(self, message_id):
        async with self.sessions() as session:
            item = await session.get(Suggestion, message_id)
        if (
            item is None
            or not item.review_message_id
            or item.snapshot.get("kind") == "bug"
            or item.snapshot.get("forwarded_reaction_added")
        ):
            return
        try:
            channel = await self.channel(item.snapshot, source=True)
            source = await channel.fetch_message(message_id)
            emoji_id = 1507168527227027456
            if not any(
                getattr(reaction.emoji, "id", None) == emoji_id and reaction.me
                for reaction in source.reactions
            ):
                await source.add_reaction(discord.PartialEmoji(name="sent", id=emoji_id))
        except discord.NotFound:
            pass  # The developer copy remains valid if the original was removed.
        except (discord.HTTPException, ValueError):
            log.warning("Forwarded suggestion reaction will retry for %s", message_id)
            return
        async with self.sessions.begin() as session:
            current = await session.get(Suggestion, message_id)
            current.snapshot = dict(current.snapshot, forwarded_reaction_added=True)

    async def update_view(self, message_id):
        async with self.sessions() as session:
            item = await session.get(Suggestion, message_id)
        if item and item.review_message_id:
            channel = await self.channel(item.snapshot)
            files = suggestion_files()
            try:
                await channel.get_partial_message(item.review_message_id).edit(
                    embeds=suggestion_embed(item),
                    attachments=files,
                    view=ReviewView(self, message_id, disabled=item.state != "review"),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            finally:
                for file in files:
                    file.close()

    async def restore(self):
        if not self.config["enabled"]:
            return
        async with self.sessions() as session:
            items = (
                await session.scalars(
                    select(Suggestion).where(
                        Suggestion.review_message_id.is_not(None),
                        Suggestion.snapshot["suggestion_channel_id"].as_string().cast(BigInteger)
                        == self.config["suggestion_channel_id"],
                    )
                )
            ).all()
        for item in items:
            self.bot.add_view(
                ReviewView(self, item.message_id, disabled=item.state != "review"),
                message_id=item.review_message_id,
            )
        self.task = asyncio.create_task(self.run())

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                async with self.sessions() as session:
                    items = (
                        await session.scalars(
                            select(Suggestion).where(
                                Suggestion.state.in_(
                                    ["collecting", "pending", "response_ready", "review"]
                                ),
                                Suggestion.snapshot["suggestion_channel_id"]
                                .as_string()
                                .cast(BigInteger)
                                == self.config["suggestion_channel_id"],
                            )
                        )
                    ).all()
            except SQLAlchemyError:
                log.warning("Suggestion database unavailable; retrying later")
                await asyncio.sleep(30)
                continue
            for item in items:
                try:
                    async with self.lock:
                        if item.state == "review":
                            await self.mark_forwarded(item.message_id)
                        elif item.state == "collecting":
                            await self.collect(item.message_id)
                        else:
                            await self.deliver(
                                item.message_id, featured=item.state == "response_ready"
                            )
                            if item.review_message_id:
                                await self.update_view(item.message_id)
                except (discord.HTTPException, SQLAlchemyError, ValueError):
                    log.warning(
                        "Suggestion %s reconciliation paused; receipt retained", item.message_id
                    )
            await asyncio.sleep(30)

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
