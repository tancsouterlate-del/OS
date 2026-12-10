import asyncio
import logging
import time

import discord
from sqlalchemy.exc import SQLAlchemyError

from tanos.proposal_delivery import post_session
from tanos.proposal_display import AREA_NAMES
from tanos.proposal_input import attachment_links
from tanos.proposal_types import TYPES, typed_title

log = logging.getLogger(__name__)


class ProposalDMView(discord.ui.View):
    def __init__(self, bot, guild_id, actor_id, request_id, choices):
        super().__init__(timeout=600)
        self.bot, self.guild_id, self.actor_id, self.request_id = (
            bot,
            guild_id,
            actor_id,
            request_id,
        )
        self.choices = list(choices)
        department_choices = [area for area in choices if area != "class_x"]
        self.area = choices[0] if len(choices) == 1 else (
            department_choices[0] if len(department_choices) == 1 else None
        )
        self.dm_channel_id = None
        self.message = None
        self.expires_at = time.monotonic() + 600
        self.saved = False
        self.state = "type"
        self.type_key = None
        self.title = self.body = self.links = ""
        self.lock = asyncio.Lock()
        self.expiry_task = asyncio.create_task(self.expire_after_delay())
        has_department_select = len(department_choices) > 1
        if has_department_select:
            select = discord.ui.Select(
                placeholder="Choose your department or Class-X",
                row=0,
                options=[
                    discord.SelectOption(label=AREA_NAMES[area], value=area)
                    for area in department_choices
                ],
            )
            select.callback = self.choose_department
            self.add_item(select)
        for index, (key, (label, _)) in enumerate(TYPES.items()):
            button = discord.ui.Button(label=label, row=1 + index // 3)

            async def choose(interaction, type_key=key):
                await self.choose_type(interaction, type_key)

            button.callback = choose
            self.add_item(button)
        self.add_control("Cancel", self.cancel_button, row=3)
        if "class_x" in choices and self.area != "class_x":
            self.add_control(
                "Class-X proposal",
                self.choose_class_x,
                row=4 if has_department_select else 0,
            )

    def add_control(self, label, callback, row=0):
        button = discord.ui.Button(label=label, row=row)
        button.callback = callback
        self.add_item(button)

    def active(self):
        return (
            not self.saved
            and self.state not in {"cancelled", "expired"}
            and time.monotonic() < self.expires_at
        )

    async def expire_after_delay(self):
        await asyncio.sleep(600)
        await self.on_timeout()

    async def interaction_check(self, interaction):
        if (
            interaction.guild_id is None
            and interaction.user.id == self.actor_id
            and interaction.channel_id == self.dm_channel_id
            and self.active()
        ):
            return True
        await interaction.response.send_message(
            "This proposal session is unavailable. Start /propose again in your server.",
            ephemeral=True,
        )
        return False

    async def choose_department(self, interaction):
        async with self.lock:
            area = interaction.data["values"][0]
            if self.state != "type" or area not in self.choices:
                await interaction.response.send_message(
                    "That department is unavailable.", ephemeral=True
                )
                return
            self.area = area
            await interaction.response.edit_message(content=self.introduction(), view=self)

    async def choose_class_x(self, interaction):
        async with self.lock:
            if self.state != "type" or "class_x" not in self.choices:
                await interaction.response.send_message(
                    "Class-X proposals are unavailable for this session.", ephemeral=True
                )
                return
            self.area = "class_x"
            await interaction.response.edit_message(content=self.introduction(), view=self)

    def introduction(self):
        department = AREA_NAMES[self.area] if self.area else "choose below"
        return f"Department: **{department}**. Choose a proposal type.\n\nYou can type `cancel` at any time. This session expires in 10 minutes."

    async def choose_type(self, interaction, type_key):
        async with self.lock:
            if self.state != "type" or self.area is None or type_key not in TYPES:
                await interaction.response.send_message(
                    "Choose your department before selecting a type.", ephemeral=True
                )
                return
            self.type_key, self.state = type_key, "title"
            await interaction.response.edit_message(
                content=f"**{TYPES[type_key][0]}** for **{AREA_NAMES[self.area]}** selected.",
                view=None,
            )
            await interaction.channel.send("Type your **title** in this DM (up to 200 characters).")

    async def receive_message(self, message):
        if (
            message.guild is not None
            or message.author.bot
            or message.author.id != self.actor_id
            or message.channel.id != self.dm_channel_id
        ):
            return
        async with self.lock:
            if not self.active():
                return
            text = message.content.strip()
            if text.lower() == "cancel":
                await self.cancel()
                await message.channel.send("Proposal cancelled. Nothing was submitted.")
                return
            if self.state == "title":
                try:
                    self.title = typed_title(text, self.type_key)
                except ValueError as error:
                    await message.channel.send(str(error))
                    return
                self.state = "body"
                await message.channel.send(
                    "Now type your **body** in one DM message (up to 4,000 characters; your Discord message limit also applies)."
                )
            elif self.state == "body":
                if not 1 <= len(text) <= 4000:
                    await message.channel.send(
                        "Body must be 1–4,000 characters. Please send it again."
                    )
                    return
                self.body, self.state = text, "ready"
                self.clear_items()
                self.add_control("Add links", self.links_button)
                self.add_control("Submit proposal", self.submit_button)
                self.add_control("Cancel", self.cancel_button)
                self.message = await message.channel.send(
                    "Title and body received. Add optional attachment links, or submit without links.",
                    view=self,
                )
            elif self.state == "ready":
                await message.channel.send(
                    "Use Add links for attachment URLs, Submit proposal to finish, or Cancel."
                )

    async def links_button(self, interaction):
        if self.state != "ready":
            await interaction.response.send_message(
                "Finish your title and body first.", ephemeral=True
            )
            return
        await interaction.response.send_modal(LinksModal(self))

    async def submit_button(self, interaction):
        async with self.lock:
            if self.state != "ready" or not self.active():
                await interaction.response.send_message(
                    "This proposal is not ready to submit.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            self.state = "submitting"
            try:
                reply = await post_session(self)
            except (ValueError, PermissionError) as error:
                reply = str(error)
            except discord.HTTPException:
                reply = "Could not verify roles or destination permissions. Check access before trying again."
            except SQLAlchemyError:
                log.error("Proposal database operation failed")
                self.saved = (
                    True  # Commit outcome may be ambiguous; preserve the original request ID.
                )
                reply = "Database operation failed. Submission needs review; do not start a duplicate proposal."
            except Exception:  # noqa: BLE001 -- preserve uncertain external/commit outcomes
                log.error("Proposal submission failed")
                self.saved = True
                reply = "Submission needs review. Check the proposal channel before resubmitting."
            if self.saved:
                await self.retire()
            else:
                self.state = "ready"
            await interaction.followup.send(reply, ephemeral=True)

    async def cancel_button(self, interaction):
        async with self.lock:
            if self.saved:
                await interaction.response.send_message(
                    "This proposal was already submitted; it cannot be cancelled here.",
                    ephemeral=True,
                )
                return
            await self.cancel()
            await interaction.response.send_message(
                "Proposal cancelled. Nothing was submitted.", ephemeral=True
            )

    async def cancel(self):
        self.state = "cancelled"
        await self.retire()

    async def retire(self):
        if self.expiry_task is not asyncio.current_task():
            self.expiry_task.cancel()
        for child in self.children:
            child.disabled = True
        self.stop()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
        self.title = self.body = self.links = ""
        sessions = getattr(self.bot, "proposal_sessions", {})
        if sessions.get(self.actor_id) is self:
            sessions.pop(self.actor_id)

    async def on_timeout(self):
        async with self.lock:
            if self.saved or self.state in {"submitting", "cancelled", "expired"}:
                return
            self.state = "expired"
            await self.retire()

    async def on_error(self, interaction, error, item):
        log.error("Proposal control failed (%s)", type(error).__name__)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Could not process the proposal control. Try again or cancel.", ephemeral=True
            )


class LinksModal(discord.ui.Modal):
    links = discord.ui.TextInput(
        label="Attachment links (optional)",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=False,
        placeholder="HTTPS links, one per line (up to five)",
    )

    def __init__(self, session):
        super().__init__(title="Proposal attachment links", timeout=300)
        self.session = session
        self.links.default = session.links

    async def on_submit(self, interaction):
        if not await self.session.interaction_check(interaction):
            return
        async with self.session.lock:
            if self.session.state != "ready":
                await interaction.response.send_message(
                    "This proposal is no longer ready for links.", ephemeral=True
                )
                return
            try:
                self.session.links = "\n".join(attachment_links(str(self.links)))
            except ValueError as error:
                await interaction.response.send_message(str(error), ephemeral=True)
                return
            await interaction.response.send_message(
                "Attachment links saved. Click Submit proposal when ready.", ephemeral=True
            )
