import discord

from tanos.config import AREA_ROLES
from tanos.policy import permissions
from tanos.proposal_audience import require_oversight_access, require_secret_audience
from tanos.proposal_display import proposal_embed, proposal_logo_files
from tanos.proposal_input import proposal_choices
from tanos.submissions import deliver, submit
from tanos.voter_ping import ping_representatives
from tanos.voting_ui import VotingView


async def post_session(session):
    bot = session.bot
    guild = bot.get_guild(session.guild_id)
    if guild is None or guild.id != bot.settings.guild_id:
        raise ValueError("The original server is unavailable")
    member = await guild.fetch_member(session.actor_id)
    roles = {role.id for role in member.roles}
    if (
        session.area not in proposal_choices(roles)
        or not permissions(session.area, roles, AREA_ROLES[session.area]).propose
    ):
        raise PermissionError(
            "Your current roles no longer allow this department. Start /propose again."
        )
    group = bot.areas["areas"][session.area]["channel_group"]
    if group is None:
        raise ValueError("This area's channels are not configured")
    channel_id = bot.areas["channel_groups"][group]["proposals"]
    channel = await bot.fetch_channel(channel_id)
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id:
        raise ValueError(
            "Proposal destination must be a text channel in the original Board of Advisors server"
        )
    bot_member = await guild.fetch_member(bot.user.id)
    access = channel.permissions_for(bot_member)
    if not (
        access.view_channel and access.send_messages and access.embed_links and access.attach_files
    ):
        raise ValueError("Bot needs View Channel, Send Messages, Embed Links and Attach Files here")
    if session.type_key == "secret":
        await require_secret_audience(channel, session.area, bot_member)
    else:
        await require_oversight_access(channel)
    sessions = bot.databases.primary_sessions
    proposal_id = await submit(
        sessions,
        request_id=session.request_id,
        guild_id=guild.id,
        actor_id=session.actor_id,
        roles=roles,
        area=session.area,
        title=session.title,
        body=session.body,
        channel_id=channel_id,
        proposal_type=session.type_key,
        links=session.links,
    )
    session.saved = True  # Any subsequent failure must not open a fresh submission automatically.

    async def send(proposal, target_id):
        if target_id != channel.id:
            raise ValueError("Channel changed; delivery needs review")
        if proposal.proposal_type == "secret":
            current_channel = await bot.fetch_channel(target_id)
            await require_secret_audience(current_channel, proposal.area, bot_member)
        embed = proposal_embed(proposal, bot.areas.get("branding", {}))
        files = proposal_logo_files(bot.areas.get("branding", {}), proposal.area)
        try:
            message = await channel.send(
                embed=embed,
                files=files,
                view=VotingView(bot, proposal.id),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        finally:
            for file in files:
                file.close()
        await ping_representatives(channel)
        return message.id

    receipt = await deliver(sessions, proposal_id, send)
    bot.voting.changed.set()
    if receipt.state == "posted":
        return f"Proposal {proposal_id} saved: https://discord.com/channels/{guild.id}/{receipt.channel_id}/{receipt.message_id}"
    return f"Proposal {proposal_id} saved, but delivery needs review. Do not resubmit it."
