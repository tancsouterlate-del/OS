"""DM-based application intake and its server-side application selector."""

import asyncio
import copy
import uuid

import aiohttp
import discord
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from tanos.models import PromotionApplication
from tanos.promotion_rules import application_name, validate_application


class ApplicationDraft:
    """A short-lived, in-memory DM interview bound to its initiating interaction."""

    def __init__(self, controller, interaction, name):
        self.controller = controller
        self.name = name
        self.owner_id = interaction.user.id
        self.origin_guild_id = interaction.guild_id
        self.origin_channel_id = interaction.channel_id
        self.config = copy.deepcopy(controller.config)
        self.application = self.config["applications"][name]
        self.roblox_id = None
        self.answers = []
        self.request_id = uuid.uuid4()
        self.lock = asyncio.Lock()
        self.task = None
        self.deadline = asyncio.get_running_loop().time() + 600

    def end(self):
        if self.controller.drafts.get(self.owner_id) is self:
            self.controller.drafts.pop(self.owner_id, None)
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
        self.answers.clear()

    async def notify(self, dm, content):
        try:
            await dm.send(content)
        except discord.HTTPException:
            # Network/permission failures must not leave an unhandled background task.
            pass

    async def collect(self):
        user = self.controller.bot.get_user(self.owner_id)
        if user is None:
            user = await self.controller.bot.fetch_user(self.owner_id)
        dm = await user.create_dm()
        label = application_name(self.name)
        try:
            await dm.send(
                f"You selected **{label}**. Reply to each question with one answer "
                "(1–500 characters). You have 10 minutes per question."
            )
            for index, question in enumerate(self.application["questions"], 1):
                while True:
                    await dm.send(f"**Question {index} of {len(self.application['questions'])}:**\n{question}")
                    message = await self.controller.bot.wait_for(
                        "message",
                        check=lambda item: item.author.id == self.owner_id and item.guild is None,
                        timeout=max(0.01, self.deadline - asyncio.get_running_loop().time()),
                    )
                    answer = message.content.strip()
                    if 1 <= len(answer) <= 500:
                        self.answers.append(answer)
                        break
                    await dm.send("Please send an answer between 1 and 500 characters.")
            await self.submit()
        except TimeoutError:
            await self.notify(dm, "Your application timed out and was not submitted. Run /apply to start again.")
        except (discord.Forbidden, discord.HTTPException):
            # If confirmation itself fails after storage, the stored request remains valid.
            pass
        finally:
            self.end()

    async def submit(self):
        controller = self.controller
        user = controller.bot.get_user(self.owner_id) or await controller.bot.fetch_user(self.owner_id)
        dm = user.dm_channel or await user.create_dm()
        try:
            source_guild = controller.bot.get_guild(self.origin_guild_id)
            if source_guild is None:
                source_guild = await controller.bot.fetch_guild(self.origin_guild_id)
            await source_guild.fetch_member(self.owner_id)
            if await controller.bloxlink.lookup(self.owner_id) != self.roblox_id:
                raise PermissionError("Your linked Roblox account changed. Please start /apply again.")
            rank = await controller.groups.rank(self.roblox_id)
            if self.name not in await controller.available_applications(self.roblox_id, rank, self.owner_id):
                raise PermissionError("You are no longer eligible for this application.")
            answers = validate_application(self.config, self.name, rank, self.answers)
            snapshot = dict(
                self.config,
                **self.application,
                application=self.name,
                answers=answers,
                discord_user_id=self.owner_id,
                originating_guild_id=self.origin_guild_id,
                originating_channel_id=self.origin_channel_id,
                intake="discord_dm",
                feedback_guild_id=self.application.get("discord_guild_id", self.config["discord_guild_id"]),
            )
            if self.application.get("department"):
                snapshot["priority_rank_at_submission"] = rank
                if not self.application.get("auto_rank"):
                    snapshot["required_rank"] = rank
            snapshot.pop("applications", None)
            snapshot.pop("department_applications", None)
            from tanos.promotions import store_application

            await store_application(controller.sessions, self.request_id, self.roblox_id, snapshot)
            await self.notify(dm, f"Your **{application_name(self.name)}** application was submitted successfully. It will be reviewed shortly.")
        except (PermissionError, ValueError) as error:
            await self.notify(dm, f"Your application was not submitted: {error}")
        except (discord.HTTPException, SQLAlchemyError, aiohttp.ClientError, RuntimeError, TimeoutError):
            await self.notify(dm, "I couldn't confirm your application was submitted. Please contact staff before trying again.")


class PriorityView(discord.ui.View):
    def __init__(self, controller, interaction, options=None):
        super().__init__(timeout=300)
        self.controller, self.owner_id, self.guild_id, self.channel_id = (
            controller, interaction.user.id, interaction.guild_id, interaction.channel_id
        )
        select = discord.ui.Select(
            placeholder="Click here to see your options",
            options=[discord.SelectOption(label=application_name(name), value=name)
                     for name in (options if options is not None else controller.config["applications"])],
        )
        select.callback = self.choose
        self.add_item(select)

    async def choose(self, interaction):
        if (interaction.user.id, interaction.guild_id, interaction.channel_id) != (
            self.owner_id, self.guild_id, self.channel_id
        ):
            await interaction.response.send_message("This selection belongs to another applicant.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = None
        try:
            controller = self.controller
            name = self.children[0].values[0]
            if name not in controller.config["applications"]:
                raise ValueError("Unknown application")
            if self.owner_id in controller.drafts:
                raise ValueError("Finish or cancel your current application first")
            draft = ApplicationDraft(controller, interaction, name)
            controller.drafts[self.owner_id] = draft
            await interaction.guild.fetch_member(self.owner_id)
            draft.roblox_id = await controller.bloxlink.lookup(self.owner_id)
            rank = await controller.groups.rank(draft.roblox_id)
            if name not in await controller.available_applications(draft.roblox_id, rank, self.owner_id):
                raise PermissionError("Your current rank or department membership is not eligible")
            validate_application(draft.config, name, rank, ["check"] * len(draft.application["questions"]))
            async with controller.sessions() as session:
                active = await session.scalar(select(PromotionApplication.id).where(
                    PromotionApplication.user_id == draft.roblox_id,
                    PromotionApplication.state != "done",
                ))
            if active:
                raise ValueError("You already have an application awaiting completion")
            await interaction.user.send(
                f"Your **{application_name(name)}** application is starting in DMs. I'll ask one question at a time."
            )
            draft.task = asyncio.create_task(draft.collect())
            await interaction.followup.send("I sent you a DM to complete your application.", ephemeral=True)
            self.stop()
        except (PermissionError, ValueError) as error:
            if draft:
                draft.end()
            await interaction.followup.send(str(error), ephemeral=True)
        except (discord.Forbidden, discord.HTTPException):
            if draft:
                draft.end()
            await interaction.followup.send(
                "I couldn't DM you. Enable direct messages from this server, then run /apply again.",
                ephemeral=True,
            )
        except (SQLAlchemyError, aiohttp.ClientError, RuntimeError, TimeoutError):
            if draft:
                draft.end()
            await interaction.followup.send("Cannot verify your account or rank right now. Try again later.", ephemeral=True)
