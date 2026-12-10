"""Security Corps quota tracking; commands are scoped to the shift channel guild."""
import asyncio
import io
import logging
import os
import re
from datetime import datetime, timezone
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from quota.parsing import event, shift
from quota.roblox import roster, resolve_username
from quota.sheets import Sheets, NCO_TAB
from quota.store import Store, points
from quota.report import shortfalls
from quota.in_requests import Requests

log = logging.getLogger(__name__)
SHIFT_CHANNEL = 1406690194157211778
EVENT_CHANNEL = 1354202222920991051
ROLES = {1153602653088129044, 1268665233153458276}

class ResetView(discord.ui.View):
    def __init__(self, cog, actor, period):
        super().__init__(timeout=60)
        self.cog, self.actor, self.period = cog, actor, period

    @discord.ui.button(label='Archive and reset', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if interaction.user.id != self.actor or not self.cog.allowed(interaction):
            await interaction.response.send_message('Only the authorized requester can confirm.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with self.cog.workflow:
            try:
                await self.cog.refresh()
                await self.cog.catch_up()
                done = await self.cog.db.reset(self.period, self.actor)
                if not done:
                    text = 'This period was already reset. No totals were added twice.'
                else:
                    text = 'Week archived, weekly minutes added to lifetime time, and weekly minutes/events cleared.'
                    try:
                        await self.cog.sync()
                    except Exception:
                        log.exception('Sheet sync after committed reset failed')
                        text += ' Google Sheets sync is pending; the bot will retry. Do not reset again to fix it.'
                await interaction.edit_original_response(content=text, view=None)
                self.stop()
            except Exception:
                log.exception('Reset failed')
                await interaction.followup.send('Reset could not finish. Check the bot logs before retrying.', ephemeral=True)

class DischargeView(discord.ui.View):
    def __init__(self, cog, actor, uid, username):
        super().__init__(timeout=60)
        self.cog, self.actor, self.uid, self.username = cog, actor, uid, username

    @discord.ui.button(label='Confirm discharge', style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if interaction.user.id != self.actor or not self.cog.allowed(interaction):
            await interaction.response.send_message('Only the authorized requester can confirm.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with self.cog.workflow:
            try:
                await self.cog.db.discharge(self.uid, self.username, self.actor)
            except Exception:
                log.exception('Could not save discharge')
                await interaction.followup.send('Discharge could not be recorded. No roster cells were cleared.', ephemeral=True)
                return
            self.cog.people.pop(self.uid, None)
            try:
                await self.cog.cleanup_discharges()
                text = f'{self.username} discharged: matching roster entries cleared. Activity history retained.'
            except Exception:
                log.exception('Discharge cleanup pending')
                text = f'{self.username} discharge recorded. Spreadsheet cleanup is pending and will retry automatically.'
            await interaction.edit_original_response(content=text, view=None)
            self.stop()

class Quotas(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = Store()
        self.sheets = Sheets()
        self.workflow = asyncio.Lock()
        self.ready = False
        self.people = {}
        self.all_people = {}
        self.layouts = {}
        self.guild_id = None
        self.missing = []

    async def cog_load(self):
        self.http = aiohttp.ClientSession()
        await self.db.open()
        self.worker.start()

    async def cog_unload(self):
        self.worker.cancel()
        await self.http.close()
        await self.db.engine.dispose()

    def allowed(self, interaction):
        return interaction.guild_id == self.guild_id and isinstance(interaction.user, discord.Member) and any(
            r.id in ROLES for r in interaction.user.roles)

    async def refresh(self):
        self.all_people = await roster(self.http)
        excluded = await self.db.discharged()
        self.people = {uid: rp for uid, rp in self.all_people.items() if uid not in excluded}
        self.layouts = await asyncio.to_thread(self.sheets.read)

    async def cleanup_discharges(self):
        for uid, record in (await self.db.discharged()).items():
            if not record.finished:
                await asyncio.to_thread(self.sheets.clear_person, record.username)
                await self.db.finish_discharge(uid)

    async def sync(self):
        await self.cleanup_discharges()
        self.layouts = await asyncio.to_thread(self.sheets.read)
        self.missing = await asyncio.to_thread(self.sheets.sync, self.layouts, self.people, await self.db.snapshot())
        if self.missing:
            log.warning('Roster rows need manual placement: %s', ', '.join(self.missing))

    async def channel(self, cid):
        return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)

    async def bootstrap(self):
        sc = await self.channel(SHIFT_CHANNEL)
        ec = await self.channel(EVENT_CHANNEL)
        if sc.guild.id != ec.guild.id:
            raise ValueError('Shift/event channels must be in the same Security Corps server')
        self.guild_id = sc.guild.id
        await asyncio.to_thread(self.sheets.connect)
        await self.refresh()
        if not (await self.db.state()).initialized:
            await self.db.initialize(Sheets.baseline(self.layouts, self.people))
        self.ready = True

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
            log.exception('Quota tracker refresh failed; will retry')

    @worker.before_loop
    async def before_worker(self):
        await self.bot.wait_until_ready()

    async def catch_up(self, kinds=('shift', 'event')):
        state = await self.db.state()
        # Re-scan unapproved event messages during this period so offline approvals are recovered.
        for kind, cid in [('shift', SHIFT_CHANNEL), ('event', EVENT_CHANNEL)]:
            if kind not in kinds:
                continue
            channel = await self.channel(cid)
            cursor = state.shift_cursor if kind == 'shift' else 0
            after = discord.Object(id=cursor) if cursor else datetime.fromisoformat(state.started)
            if kind == 'shift':
                last = cursor
                try:
                    async for message in channel.history(limit=None, after=after, oldest_first=True):
                        await self.process_shift(message)
                        last = message.id
                finally:
                    if last > cursor:
                        await self.db.cursor('shift', last)
                continue
            async for message in channel.history(limit=None, after=after, oldest_first=True):
                if self.db.is_logged(message.id):
                    continue
                for reaction in message.reactions:
                    if str(reaction.emoji) != '✅':
                        continue
                    async for user in reaction.users():
                        member = await channel.guild.fetch_member(user.id)
                        if not member.bot and any(r.id in ROLES for r in member.roles):
                            await self.process_event(message, member.id)
                            break

    async def process_shift(self, message):
        if not message.webhook_id:
            return
        trusted = os.getenv('SHIFT_WEBHOOK_ID')
        if trusted and message.webhook_id != int(trusted):
            return
        try:
            parsed = shift([e.to_dict() for e in message.embeds])
            if not parsed:
                return
            uid = parsed['user_id']
            if uid in await self.db.discharged():
                return
            if uid not in self.people:
                await self.refresh()
            if uid not in self.people:
                raise ValueError('Shift user is not in the Security Corps group')
            await self.db.credit(message.id, uid, self.people[uid]['username'], 'shift', parsed['seconds'],
                                 source=parsed['reported_total'])
        except ValueError as error:
            log.warning('Invalid shift %s: %s', message.id, error)
            await message.add_reaction('⚠️')

    async def process_event(self, message, approver):
        state = await self.db.state()
        if message.created_at < datetime.fromisoformat(state.started):
            return
        try:
            has_image = any((a.content_type or '').startswith('image/') or
                a.filename.lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif')) for a in message.attachments)
            data = event(message.content, has_image)
            if data['username'].casefold() in {d.username.casefold() for d in (await self.db.discharged()).values()}:
                return
            uid = next((uid for uid, p in self.people.items() if p['username'].casefold() == data['username'].casefold()), None)
            if uid is None or self.people[uid]['rank'] not in ('Senior Guard', 'Master Guard'):
                raise ValueError('Host must be a current Senior Guard or Master Guard')
            await self.db.credit(message.id, uid, self.people[uid]['username'], data['category'], 1,
                                 source=message.content, approver=approver)
        except ValueError as error:
            log.warning('Invalid event %s: %s', message.id, error)
            await message.add_reaction('⚠️')

    @commands.Cog.listener()
    async def on_message(self, message):
        if not self.ready or message.channel.id != SHIFT_CHANNEL:
            return
        async with self.workflow:
            try:
                # Recover earlier messages first; never advance a cursor past an unprocessed gap.
                await self.catch_up(('shift',))
                await self.process_shift(message)
                await self.sync()
            except Exception:
                log.exception('Shift processing/sync failed; worker will retry')

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if not self.ready or payload.channel_id != EVENT_CHANNEL or str(payload.emoji) != '✅':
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
                log.exception('Event processing/sync failed; worker will retry')

    @app_commands.command(name='quota-check', description='List personnel below weekly activity quotas.')
    @app_commands.guild_only()
    async def quota_check(self, interaction: discord.Interaction):
        if not self.ready or not self.allowed(interaction):
            await interaction.response.send_message('Tracker not ready, or an authorized Security Corps role is required.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with self.workflow:
            try:
                await self.refresh()
                await self.catch_up()
                snapshot = await self.db.snapshot()
                exempt = {name for name, row in self.layouts[NCO_TAB]['entries'].items()
                    if row['values']['exempt'] is True or str(row['values']['exempt']).upper() == 'TRUE'}
                exempt_ids = await Requests(self.db).exempt_ids()
                exempt.update(rp['username'].casefold() for uid, rp in self.people.items() if uid in exempt_ids)
                text = shortfalls(self.people, snapshot, exempt)
                if len(text) <= 1800:
                    await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
                else:
                    await interaction.followup.send('Weekly quota results', file=discord.File(io.BytesIO(text.encode()), filename='quota-check.txt'), ephemeral=True)
            except Exception:
                log.exception('Quota check failed')
                await interaction.followup.send('Could not retrieve complete roster/log data. No quota report was issued.', ephemeral=True)

    @app_commands.command(name='discharge', description='Remove a Roblox username from the tracked rosters.')
    @app_commands.describe(username='Exact Roblox username to remove from MF, TFD and NCO rosters')
    @app_commands.guild_only()
    async def discharge(self, interaction: discord.Interaction, username: str):
        if not self.ready or not self.allowed(interaction):
            await interaction.response.send_message('Tracker not ready, or an authorized Security Corps role is required.', ephemeral=True)
            return
        username = username.strip()
        if not re.fullmatch(r'[A-Za-z0-9_]{3,20}', username):
            await interaction.response.send_message('Enter one exact Roblox username.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with self.workflow:
            try:
                await self.refresh()
                uid = next((uid for uid, rp in self.all_people.items() if rp['username'].casefold() == username.casefold()), None)
                if uid is None:
                    uid, username = await resolve_username(self.http, username)
                else:
                    username = self.all_people[uid]['username']
                if uid in await self.db.discharged():
                    await interaction.followup.send('That person is already discharged. Any pending cleanup will retry automatically.', ephemeral=True)
                    return
                ranges = self.sheets.discharge_ranges(self.layouts, username)
                if not ranges:
                    await interaction.followup.send('No matching username was found in MF Roster, TFD Roster or NCO Roster. Nothing changed.', ephemeral=True)
                    return
                locations = ', '.join(r.split('!')[0].strip("'") for r in ranges)
                await interaction.followup.send(
                    f'Remove {username} (Roblox ID {uid}) from {locations}? Row contents will be cleared; formatting and activity history will remain. Future quota tracking for this ID will stop. This does not remove Roblox group membership or Discord roles.',
                    view=DischargeView(self, interaction.user.id, uid, username), ephemeral=True)
            except Exception:
                log.exception('Discharge lookup failed')
                await interaction.followup.send('Could not verify the username and roster rows. Nothing changed.', ephemeral=True)

    @app_commands.command(name='reset', description='Archive the week and reset weekly time and event counts.')
    @app_commands.guild_only()
    async def reset(self, interaction: discord.Interaction):
        if not self.ready or not self.allowed(interaction):
            await interaction.response.send_message('Tracker not ready, or an authorized Security Corps role is required.', ephemeral=True)
            return
        state = await self.db.state()
        await interaction.response.send_message(
            f'Archive period {state.period}, add weekly minutes to lifetime totals, and clear weekly minutes/events?',
            view=ResetView(self, interaction.user.id, state.period), ephemeral=True)

async def setup(bot):
    await bot.add_cog(Quotas(bot))
