"""IN form, bot-owned review webhook, officer reactions and applicant DMs."""
import asyncio
import logging
import os
import re
import discord
from discord import app_commands
from discord.ext import commands, tasks
from quota.in_requests import Requests, end_date
from quota.roblox import resolve_username
from quota.sheets import TIME_TABS
from cogs.quotas import ROLES

log=logging.getLogger(__name__)

class INForm(discord.ui.Modal,title='Inactivity Notice Request'):
    username=discord.ui.TextInput(label='Roblox username',min_length=3,max_length=20)
    until=discord.ui.TextInput(label='Exempt through (YYYY-MM-DD)',placeholder='2026-10-31',min_length=10,max_length=10)
    reason=discord.ui.TextInput(label='Reason',style=discord.TextStyle.paragraph,min_length=1,max_length=1000)
    def __init__(self,cog):
        super().__init__(timeout=300)
        self.cog=cog
    async def on_submit(self,interaction):
        await interaction.response.defer(ephemeral=True)
        cog=self.cog
        try:
            name=str(self.username).strip()
            if not re.fullmatch(r'[A-Za-z0-9_]{3,20}',name):raise ValueError('Enter one exact Roblox username')
            until=end_date(str(self.until))
            if not str(self.reason).strip():raise ValueError('Enter a reason for your request')
            async with cog.quotas.workflow:
                await cog.quotas.refresh()
                uid=next((uid for uid,rp in cog.quotas.all_people.items() if rp['username'].casefold()==name.casefold()),None)
                if uid is None:uid,name=await resolve_username(cog.quotas.http,name)
                else:name=cog.quotas.all_people[uid]['username']
                if uid in await cog.quotas.db.discharged():raise ValueError('That account is discharged from the tracked roster')
                layouts=cog.quotas.layouts
                if not any(name.casefold() in layouts[t]['entries'] and 'exempt until' in layouts[t]['cols'] for t in TIME_TABS):
                    raise ValueError('No matching roster entry with EXEMPT UNTIL was found')
                await cog.review_channel()
                item=await cog.requests.create(interaction.user.id,uid,name,until,str(self.reason).strip(),cog.channel_id)
                try:
                    await cog.publish(item)
                    text='Your IN request was submitted for officer review. You will receive the decision by DM if your privacy settings allow it.'
                except Exception:
                    log.exception('IN submission queued for publication')
                    text='Your IN request was saved. Publishing to the officer review channel is pending and will retry automatically.'
            await interaction.followup.send(text,ephemeral=True)
        except ValueError as error:
            await interaction.followup.send(str(error),ephemeral=True)
        except Exception:
            log.exception('IN submission failed')
            await interaction.followup.send('Could not submit the request. Check with an officer before retrying.',ephemeral=True)

class InRequests(commands.Cog):
    def __init__(self,bot):
        self.bot=bot
        self.channel_id=int(os.getenv('IN_REVIEW_CHANNEL_ID','0'))
        self.hook=None
    @property
    def quotas(self):return self.bot.get_cog('Quotas')
    @property
    def requests(self):return Requests(self.quotas.db)
    async def cog_load(self):self.worker.start()
    async def cog_unload(self):self.worker.cancel()

    async def review_channel(self):
        if not self.channel_id:raise ValueError('IN requests are not configured yet. Ask an officer to set the review channel.')
        channel=self.bot.get_channel(self.channel_id) or await self.bot.fetch_channel(self.channel_id)
        if channel.guild.id!=self.quotas.guild_id:raise ValueError('IN review channel must be in the Security Corps server')
        return channel
    async def webhook(self):
        if self.hook:return self.hook
        channel=await self.review_channel()
        hooks=await channel.webhooks()
        self.hook=next((h for h in hooks if h.name=='TanOS IN Requests' and h.user and h.user.id==self.bot.user.id),None)
        if self.hook is None:self.hook=await channel.create_webhook(name='TanOS IN Requests',reason='Officer review of inactivity notices')
        return self.hook

    async def publish(self,item):
        channel=await self.review_channel()
        hook=await self.webhook()
        message=None
        if item.message_id:
            try:message=await channel.fetch_message(item.message_id)
            except discord.NotFound:
                # A manually deleted pending request stays pending for administrative review.
                log.warning('Pending IN review message missing: %s',item.id)
                return
        else:
            from datetime import datetime
            async for candidate in channel.history(limit=None,after=datetime.fromisoformat(item.created),oldest_first=True):
                if candidate.webhook_id==hook.id and candidate.embeds and candidate.embeds[0].footer.text=='IN request '+item.id:
                    message=candidate
                    break
            if message is None:
                embed=discord.Embed(title='IN request — officer review',description=item.reason,color=0x5865F2)
                embed.add_field(name='Requester',value=f'<@{item.discord_id}> (Discord ID {item.discord_id})',inline=False)
                embed.add_field(name='Claimed Roblox account — verify identity',value=f'{item.username} (ID {item.person_id})',inline=False)
                embed.add_field(name='Exempt through',value=item.until+' (America/Chicago; inclusive)',inline=False)
                embed.add_field(name='Decision',value='Authorized officer: ✅ accept or ❌ decline. Verify that the requester owns the claimed Roblox account.',inline=False)
                embed.set_footer(text='IN request '+item.id)
                message=await hook.send(embed=embed,wait=True,allowed_mentions=discord.AllowedMentions.none())
            await self.requests.update(item.id,message_id=message.id)
        await message.add_reaction('✅')
        await message.add_reaction('❌')

    async def finish(self,item):
        if item.status=='accepting':
            await asyncio.to_thread(self.quotas.sheets.set_exempt_until,item.username,item.until)
            await self.requests.update(item.id,status='accepted')
            item.status='accepted'
        if item.status not in ('accepted','declined'):return
        if not item.notified:
            user=self.bot.get_user(item.discord_id) or await self.bot.fetch_user(item.discord_id)
            try:
                if item.status=='accepted':
                    text=f'Your IN request for {item.username} was accepted. You are exempt through {item.until} (America/Chicago).'
                else:text=f'Your IN request for {item.username}, ending {item.until}, was declined.'
                await user.send(text,allowed_mentions=discord.AllowedMentions.none())
                await self.requests.update(item.id,notified=1)
            except discord.Forbidden:
                log.warning('IN decision DM blocked by recipient settings: request %s',item.id)
                await self.requests.update(item.id,notified=2)
        if not item.cleaned:
            channel=await self.review_channel()
            if item.message_id:
                try:await channel.get_partial_message(item.message_id).delete()
                except discord.NotFound:pass
            await self.requests.update(item.id,cleaned=1)

    async def review(self,channel,message,actor,accept):
        if not message.webhook_id or message.webhook_id!=(await self.webhook()).id or not message.embeds:return
        footer=message.embeds[0].footer.text or ''
        if not footer.startswith('IN request '):return
        rid=footer.removeprefix('IN request ')
        item=next((r for r in await self.requests.all() if r.id==rid and r.channel_id==channel.id),None)
        if not item or item.message_id not in (0,message.id):return
        await self.requests.update(rid,message_id=message.id)
        if await self.requests.decide(rid,actor,accept):
            item.message_id=message.id
            item.status='accepting' if accept else 'declined'
            await self.finish(item)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self,payload):
        if not self.quotas.ready or payload.channel_id!=self.channel_id or str(payload.emoji) not in ('✅','❌'):return
        channel=await self.review_channel()
        member=await channel.guild.fetch_member(payload.user_id)
        if member.bot or not any(r.id in ROLES for r in member.roles):return
        try:
            async with self.quotas.workflow:
                await self.review(channel,await channel.fetch_message(payload.message_id),member.id,str(payload.emoji)=='✅')
        except ValueError as error:log.warning('IN review declined to proceed: %s',error)
        except Exception:log.exception('IN review processing pending; worker will retry')

    @tasks.loop(seconds=60)
    async def worker(self):
        if not self.channel_id or not self.quotas.ready:return
        try:
            async with self.quotas.workflow:
                channel=await self.review_channel()
                for item in await self.requests.all():
                    if item.status=='pending':
                        await self.publish(item)
                        current=next(r for r in await self.requests.all() if r.id==item.id)
                        if not current.message_id:continue
                        try:message=await channel.fetch_message(current.message_id)
                        except discord.NotFound:continue
                        votes=[]
                        for reaction in message.reactions:
                            if str(reaction.emoji) not in ('✅','❌'):continue
                            async for user in reaction.users():
                                member=await channel.guild.fetch_member(user.id)
                                if not member.bot and any(r.id in ROLES for r in member.roles):votes.append((member.id,str(reaction.emoji)=='✅'))
                        if votes:
                            # Conflicting offline votes require officers to remove one side.
                            if len({v[1] for v in votes})==1:await self.review(channel,message,*votes[0])
                    elif item.status=='accepting' or not item.notified or not item.cleaned:
                        await self.finish(item)
        except Exception:log.exception('IN request worker failed; will retry')
    @worker.before_loop
    async def before_worker(self):await self.bot.wait_until_ready()

    @app_commands.command(name='in-request',description='Submit an inactivity notice for officer review.')
    @app_commands.guild_only()
    async def in_request(self,interaction:discord.Interaction):
        if not self.quotas.ready or interaction.guild_id!=self.quotas.guild_id:
            await interaction.response.send_message('The Security Corps tracker is not ready in this server.',ephemeral=True)
            return
        if not self.channel_id:
            await interaction.response.send_message('IN requests are not configured yet. Ask an officer to set the review channel.',ephemeral=True)
            return
        await interaction.response.send_modal(INForm(self))

async def setup(bot):await bot.add_cog(InRequests(bot))
