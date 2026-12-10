"""Security Corps quota tracking; commands are scoped to the shift channel guild."""

import asyncio
import logging
import os
import re
import time
from datetime import datetime

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from quota.exile import ExileError, Exiler, ExileUncertain
from quota.in_requests import Requests
from quota.parsing import event, shift
from quota.roblox import resolve_username, roster
from quota.sheets import NCO_TAB, Sheets
from quota.store import Store
from quota.weeks import week_label
from tanos.proposal_display import LOGO_DIRECTORY
from tanos.quota_award_roles import AwardRoleError, AwardRoles
from tanos.quota_post_ui import (
    QUOTA_NOTIFY_ROLES,
    award_winners,
    member_award_lines,
    quota_post_messages,
    rank_number,
)
from tanos.quota_report_ui import QuotaReportView, quota_report_pages

log = logging.getLogger(__name__)
SHIFT_CHANNEL = 1406690194157211778
EVENT_CHANNEL = 1354202222920991051
ROLES = {1153602653088129044, 1268665233153458276}
IGNORED_QUOTA_USERS = frozenset({"shiny_matt", "force8660", "monarchcorpos", "novacorpssuh"})


class ResetView(discord.ui.View):
    def __init__(self, cog, actor, period, week):
        super().__init__(timeout=60)
        self.cog, self.actor, self.period = cog, actor, period
        self.week = week

    @discord.ui.button(label="Archive and reset", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if interaction.user.id != self.actor or not await self.cog.authorized(interaction):
            await interaction.response.send_message(
                "Only the authorized requester can confirm.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        async with self.cog.workflow:
            try:
                await self.cog.refresh()
                await self.cog.catch_up()
                done = await self.cog.db.reset(self.period, self.actor)
                if not done:
                    text = "These weekly totals were already reset. No totals were added twice."
                else:
                    text = f"{self.week} archived. Weekly minutes added to lifetime time, and weekly minutes/events cleared."
                    try:
                        await self.cog.sync()
                    except Exception:
                        log.exception("Sheet sync after committed reset failed")
                        text += " Google Sheets sync is pending; the bot will retry. Do not reset again to fix it."
                await interaction.edit_original_response(content=text, view=None)
                self.stop()
            except Exception:
                log.exception("Reset failed")
                await interaction.followup.send(
                    "Reset could not finish. Check the bot logs before retrying.", ephemeral=True
                )


class DischargeView(discord.ui.View):
    def __init__(self, cog, actor, uid, username):
        super().__init__(timeout=60)
        self.cog, self.actor, self.uid, self.username = cog, actor, uid, username

    @discord.ui.button(label="Confirm discharge", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if interaction.user.id != self.actor or not await self.cog.authorized(interaction):
            await interaction.response.send_message(
                "Only the authorized requester can confirm.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        async with self.cog.workflow:
            try:
                await self.cog.exiler.preflight(self.uid)
                await self.cog.db.discharge(
                    self.uid, self.username, self.actor, requires_exile=True
                )
            except ExileError as error:
                await interaction.followup.send(str(error), ephemeral=True)
                return
            except Exception:
                log.exception("Could not save discharge")
                await interaction.followup.send(
                    "Discharge could not be recorded. No roster rows were deleted.", ephemeral=True
                )
                return
            self.cog.people.pop(self.uid, None)
            try:
                record = (await self.cog.db.discharged())[self.uid]
                await self.cog.complete_discharge(self.uid, record)
                text = f"{self.username} discharged: Security Corps group removal verified and matching roster rows deleted. Activity history retained."
            except ExileError as error:
                text = str(error)
            except Exception:
                log.exception("Discharge cleanup pending")
                text = f"{self.username} discharge recorded. Spreadsheet cleanup is pending and will retry automatically."
            await interaction.edit_original_response(content=text, view=None)
            self.stop()


class Quotas(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = Store(bot.settings.primary_url)
        self.sheets = Sheets()
        self.workflow = asyncio.Lock()
        self.ready = False
        self.recover_shifts = True
        self.roster_checked = 0.0
        self.people = {}
        self.all_people = {}
        self.layouts = {}
        self.guild_id = None
        self.missing = []

    async def cog_load(self):
        self.http = aiohttp.ClientSession()
        self.exiler = Exiler(self.http)
        await self.db.open()
        self.worker.start()

    async def cog_unload(self):
        self.worker.cancel()
        await self.http.close()
        await self.db.engine.dispose()

    def allowed(self, interaction):
        return (
            interaction.guild_id == self.guild_id
            and isinstance(interaction.user, discord.Member)
            and any(r.id in ROLES for r in interaction.user.roles)
        )

    async def authorized(self, interaction):
        if interaction.guild_id != self.guild_id or interaction.user.bot:
            return False
        member = await interaction.guild.fetch_member(interaction.user.id)
        return not member.bot and any(role.id in ROLES for role in member.roles)

    async def refresh_roster(self):
        self.all_people = await roster(self.http)
        self.roster_checked = time.monotonic()
        excluded = await self.db.discharged()
        self.people = {
            uid: rp
            for uid, rp in self.all_people.items()
            if uid not in excluded and rp["username"].casefold() not in IGNORED_QUOTA_USERS
        }

    async def refresh(self):
        await self.refresh_roster()
        self.layouts = await asyncio.to_thread(self.sheets.read)

    async def complete_discharge(self, uid, record):
        if record.finished:
            return
        if record.requires_exile and record.exile_state != "confirmed":
            if record.exile_state in {"sending", "uncertain"}:
                if await self.exiler.group_rank(uid):
                    raise ExileUncertain(
                        "Group removal is uncertain and needs officer review. Roster rows remain intact; the bot will only check membership, without repeating the exile."
                    )
            else:
                await self.exiler.preflight(uid)
                await self.db.set_exile_state(uid, "sending")
                try:
                    await self.exiler.exile(uid)
                except ExileUncertain:
                    await self.db.set_exile_state(uid, "uncertain")
                    raise
                except ExileError:
                    await self.db.set_exile_state(uid, "pending")
                    raise
            await self.db.set_exile_state(uid, "confirmed")
        await asyncio.to_thread(self.sheets.delete_person_rows, record.username)
        await self.db.finish_discharge(uid)

    async def cleanup_discharges(self):
        for uid, record in (await self.db.discharged()).items():
            if not record.finished:
                try:
                    await self.complete_discharge(uid, record)
                except ExileError as error:
                    log.warning("Discharge %s pending: %s", uid, error)
                except Exception:
                    log.exception("Discharge %s cleanup pending", uid)

    async def sync(self):
        await self.cleanup_discharges()
        self.layouts = await asyncio.to_thread(self.sheets.read)
        self.missing = await asyncio.to_thread(
            self.sheets.sync, self.layouts, self.people, await self.db.snapshot()
        )
        if self.missing:
            log.warning("Roster rows need manual placement: %s", ", ".join(self.missing))

    async def channel(self, cid):
        return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)

    async def bootstrap(self):
        sc = await self.channel(SHIFT_CHANNEL)
        ec = await self.channel(EVENT_CHANNEL)
        if sc.guild.id != ec.guild.id:
            raise ValueError("Shift/event channels must be in the same Security Corps server")
        self.guild_id = sc.guild.id
        await asyncio.to_thread(self.sheets.connect)
        await self.refresh()
        if not (await self.db.state()).initialized:
            await self.db.initialize(Sheets.baseline(self.layouts, self.people))
        self.ready = True
        log.info("Quota tracker ready: %s current Security Corps members", len(self.people))

    @tasks.loop(seconds=60)
    async def worker(self):
        try:
            async with self.workflow:
                if not self.ready:
                    await self.bootstrap()
                else:
                    await self.refresh()
                await self.catch_up()
                await self.sync()
        except Exception:
            log.exception("Quota tracker refresh failed; will retry")

    @worker.before_loop
    async def before_worker(self):
        await self.bot.wait_until_ready()

    async def catch_up(self):
        state = await self.db.state()
        # Re-scan unapproved event messages during this period so offline approvals are recovered.
        for kind, cid in [("shift", SHIFT_CHANNEL), ("event", EVENT_CHANNEL)]:
            channel = await self.channel(cid)
            cursor = state.shift_cursor if kind == "shift" and not self.recover_shifts else 0
            after = discord.Object(id=cursor) if cursor else datetime.fromisoformat(state.started)
            async for message in channel.history(limit=None, after=after, oldest_first=True):
                if kind == "shift":
                    await self.process_shift(message)
                    await self.db.cursor("shift", message.id)
                else:
                    for reaction in message.reactions:
                        if str(reaction.emoji) != "✅":
                            continue
                        async for user in reaction.users():
                            try:
                                member = await channel.guild.fetch_member(user.id)
                            except discord.NotFound:
                                continue
                            if not member.bot and any(r.id in ROLES for r in member.roles):
                                await self.process_event(message, member.id)
                                break

        self.recover_shifts = False

    async def process_shift(self, message):
        if not message.webhook_id:
            return
        trusted = os.getenv("SHIFT_WEBHOOK_ID")
        if trusted and message.webhook_id != int(trusted):
            return
        try:
            parsed = shift([e.to_dict() for e in message.embeds])
            if not parsed:
                return
            uid = parsed["user_id"]
            if uid in await self.db.discharged():
                return
            if uid not in self.people and time.monotonic() - getattr(self, "roster_checked", 0.0) >= 60:
                await self.refresh_roster()
            person = self.all_people.get(uid)
            if person and person["username"].casefold() in IGNORED_QUOTA_USERS:
                return
            if uid not in self.people:
                raise ValueError("Shift user is not in the Security Corps group")
            await self.db.credit(
                message.id,
                uid,
                self.people[uid]["username"],
                "shift",
                parsed["seconds"],
                source=parsed["reported_total"],
            )
            for reaction in message.reactions:
                if str(reaction.emoji) == "⚠️" and reaction.me:
                    await message.remove_reaction(reaction.emoji, self.bot.user)

        except ValueError as error:
            log.warning("Invalid shift %s: %s", message.id, error)
            await message.add_reaction("⚠️")

    async def process_event(self, message, approver):
        state = await self.db.state()
        if message.created_at < datetime.fromisoformat(state.started):
            return
        try:
            has_image = any(
                (a.content_type or "").startswith("image/")
                or a.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
                for a in message.attachments
            )
            data = event(message.content, has_image)
            if data["username"].casefold() in IGNORED_QUOTA_USERS:
                return
            if any(
                person["username"].casefold() == data["username"].casefold()
                and rank_number(person) >= 11
                for person in self.all_people.values()
            ):
                return
            if data["username"].casefold() in {
                d.username.casefold() for d in (await self.db.discharged()).values()
            }:
                return
            uid = next(
                (
                    uid
                    for uid, p in self.people.items()
                    if p["username"].casefold() == data["username"].casefold()
                ),
                None,
            )
            if uid is None:
                raise ValueError("Host must be a current Security Corps member")
            await self.db.credit(
                message.id,
                uid,
                self.people[uid]["username"],
                data["category"],
                1,
                source=message.content,
                approver=approver,
            )
            for reaction in message.reactions:
                if str(reaction.emoji) == "\u26a0\ufe0f" and reaction.me:
                    await message.remove_reaction(reaction.emoji, self.bot.user)

        except ValueError as error:
            log.warning("Invalid event %s: %s", message.id, error)
            await message.add_reaction("⚠️")

    @commands.Cog.listener()
    async def on_message(self, message):
        if not self.ready or message.channel.id != SHIFT_CHANNEL:
            return
        async with self.workflow:
            try:
                # Recover earlier messages first; never advance a cursor past an unprocessed gap.
                await self.catch_up()
                await self.process_shift(message)
                await self.sync()
            except Exception:
                log.exception("Shift processing/sync failed; worker will retry")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if not self.ready or payload.channel_id != EVENT_CHANNEL or str(payload.emoji) != "✅":
            return
        guild = self.bot.get_guild(self.guild_id)
        member = await guild.fetch_member(payload.user_id)
        if member.bot or not any(r.id in ROLES for r in member.roles):
            return
        async with self.workflow:
            try:
                await self.refresh()
                channel = await self.channel(EVENT_CHANNEL)
                await self.process_event(await channel.fetch_message(payload.message_id), member.id)
                await self.sync()
            except Exception:
                log.exception("Event processing/sync failed; worker will retry")

    def quota_people(self):
        main_force = self.layouts["MF Roster"]["entries"]
        return {
            uid: person
            for uid, person in self.people.items()
            if person["username"].casefold() in main_force
        }

    async def exempt_names(self):
        exempt = {
            name
            for name, row in self.layouts[NCO_TAB]["entries"].items()
            if row["values"]["exempt"] is True or str(row["values"]["exempt"]).upper() == "TRUE"
        }
        exempt_ids = await Requests(self.db).exempt_ids()
        exempt.update(
            rp["username"].casefold() for uid, rp in self.people.items() if uid in exempt_ids
        )
        return exempt

    @app_commands.command(
        name="quota-check", description="List personnel below weekly activity quotas."
    )
    @app_commands.guild_only()
    async def quota_check(self, interaction: discord.Interaction):
        if not self.ready or not await self.authorized(interaction):
            await interaction.response.send_message(
                "Tracker not ready, or an authorized Security Corps role is required.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        async with self.workflow:
            try:
                await self.refresh()
                await self.catch_up()
                snapshot = await self.db.snapshot()
                exempt = await self.exempt_names()
                label = week_label((await self.db.state()).started)
                pages = quota_report_pages(self.people, snapshot, exempt, label)
                logo = discord.File(LOGO_DIRECTORY / "security.png")
                try:
                    await interaction.followup.send(
                        embed=pages[0],
                        file=logo,
                        view=QuotaReportView(self, interaction.user.id, pages)
                        if len(pages) > 1
                        else None,
                        ephemeral=True,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                finally:
                    logo.close()
            except Exception:
                log.exception("Quota check failed")
                await interaction.followup.send(
                    "Could not retrieve complete roster/log data. No quota report was issued.",
                    ephemeral=True,
                )

    @app_commands.command(
        name="quota-post", description="Post the full weekly quota report in this channel."
    )
    @app_commands.guild_only()
    async def quota_post(self, interaction: discord.Interaction):
        if not self.ready or not await self.authorized(interaction):
            await interaction.response.send_message(
                "Tracker not ready, or an authorized Security Corps role is required.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        sent = 0
        async with self.workflow:
            try:
                await self.refresh()
                await self.catch_up()
                snapshot = await self.db.snapshot()
                winners = award_winners(self.people, snapshot, self.layouts)
                award_roles = AwardRoles(self.bot, self.bot.promotions.bloxlink)
                plan = await award_roles.prepare(interaction.guild, winners)
                messages = quota_post_messages(
                    self.quota_people(),
                    snapshot,
                    await self.exempt_names(),
                    week_label((await self.db.state()).started),
                    award_lines=member_award_lines(
                        self.people, snapshot, self.layouts, winners=winners
                    ),
                )
                if not await self.authorized(interaction):
                    raise ValueError("Officer authorization changed before publication")
                winner_ids = {
                    row["discord_id"]
                    for rows in winners.values()
                    for row in rows
                    if row.get("discord_id")
                }
                for text in messages:
                    mentions = discord.AllowedMentions(
                        everyone=False,
                        roles=[
                            discord.Object(id=role_id)
                            for role_id in QUOTA_NOTIFY_ROLES
                            if f"<@&{role_id}>" in text
                        ],
                        replied_user=False,
                        users=[
                            discord.Object(id=uid)
                            for uid in sorted(winner_ids)
                            if f"<@{uid}>" in text
                        ],
                    )
                    await interaction.channel.send(text, allowed_mentions=mentions)
                    sent += 1
                try:
                    await award_roles.apply(plan)
                except Exception:
                    log.exception("Quota report posted but award role replacement incomplete")
                    await interaction.followup.send(
                        "Quota report posted, but award role replacement did not finish. Check TanOS's role permissions and rerun /quota-post to reconcile the award roles.",
                        ephemeral=True,
                    )
                    return
                await interaction.followup.send(
                    "Quota report posted and award roles updated.", ephemeral=True
                )
            except AwardRoleError as error:
                await interaction.followup.send(str(error), ephemeral=True)
            except Exception:
                log.exception("Quota post failed after %s messages", sent)
                text = (
                    f"Posting stopped after {sent} messages. Check this channel before retrying."
                    if sent
                    else "Could not retrieve complete roster/log data or post to this channel. No quota post was issued."
                )
                await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(
        name="discharge", description="Exile a Security Corps member and delete their roster rows."
    )
    @app_commands.describe(username="Exact Roblox username to remove from MF, TFD and NCO rosters")
    @app_commands.guild_only()
    async def discharge(self, interaction: discord.Interaction, username: str):
        if not self.ready or not await self.authorized(interaction):
            await interaction.response.send_message(
                "Tracker not ready, or an authorized Security Corps role is required.",
                ephemeral=True,
            )
            return
        username = username.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
            await interaction.response.send_message(
                "Enter one exact Roblox username.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        async with self.workflow:
            try:
                await self.refresh()
                uid = next(
                    (
                        uid
                        for uid, rp in self.all_people.items()
                        if rp["username"].casefold() == username.casefold()
                    ),
                    None,
                )
                if uid is None:
                    uid, username = await resolve_username(self.http, username)
                else:
                    username = self.all_people[uid]["username"]
                if uid in await self.db.discharged():
                    await interaction.followup.send(
                        "That person is already discharged. Any pending cleanup will retry automatically.",
                        ephemeral=True,
                    )
                    return
                ranges = self.sheets.discharge_ranges(self.layouts, username)
                if not ranges:
                    await interaction.followup.send(
                        "No matching username was found in MF Roster, TFD Roster or NCO Roster. Nothing changed.",
                        ephemeral=True,
                    )
                    return
                locations = ", ".join(r.split("!")[0].strip("'") for r in ranges)
                await interaction.followup.send(
                    f"Remove {username} (Roblox ID {uid}) from {locations}? Their entire roster rows will be deleted and the rows below will move up. Activity history will remain. Future quota tracking for this ID will stop. They will also be exiled from the Security Corps Roblox group before roster deletion. Discord roles are unchanged.",
                    view=DischargeView(self, interaction.user.id, uid, username),
                    ephemeral=True,
                )
            except Exception:
                log.exception("Discharge lookup failed")
                await interaction.followup.send(
                    "Could not verify the username and roster rows. Nothing changed.",
                    ephemeral=True,
                )

    @app_commands.command(
        name="reset", description="Archive the week and reset weekly time and event counts."
    )
    @app_commands.guild_only()
    async def reset(self, interaction: discord.Interaction):
        if not self.ready or not await self.authorized(interaction):
            await interaction.response.send_message(
                "Tracker not ready, or an authorized Security Corps role is required.",
                ephemeral=True,
            )
            return
        state = await self.db.state()
        await interaction.response.send_message(
            f"Archive **{week_label(state.started)}** (Chicago time), add weekly minutes to lifetime totals, and clear weekly minutes/events?",
            view=ResetView(self, interaction.user.id, state.period, week_label(state.started)),
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(Quotas(bot))
