import logging
from types import SimpleNamespace

import discord
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from tanos.models import Proposal, ProposalPost
from tanos.policy import is_class_x
from tanos.voting import StaleRosterError

VETO_EMOJI_ID = 1503761664175112302
log = logging.getLogger(__name__)


async def handle_veto_reaction(bot, payload):
    if (
        payload.guild_id != bot.settings.guild_id
        or payload.emoji.id != VETO_EMOJI_ID
        or payload.user_id == bot.user.id
    ):
        return
    try:
        guild = bot.get_guild(payload.guild_id)
        if guild is None:
            return
        member = await guild.fetch_member(payload.user_id)
        if member.bot or not is_class_x({role.id for role in member.roles}):
            return
        async with bot.databases.primary_sessions() as session:
            proposal = await session.scalar(
                select(Proposal)
                .join(ProposalPost)
                .where(
                    Proposal.guild_id == payload.guild_id,
                    Proposal.status == "submitted",
                    ProposalPost.state == "posted",
                    ProposalPost.channel_id == payload.channel_id,
                    ProposalPost.message_id == payload.message_id,
                )
            )
        if proposal is None:
            return
        context = SimpleNamespace(
            user=member,
            channel_id=payload.channel_id,
            message=SimpleNamespace(id=payload.message_id),
        )
        await bot.voting.cast(proposal.id, context, "veto")
        group = bot.areas["areas"]["class_x"]["channel_group"]
        channel = await bot.fetch_channel(bot.areas["channel_groups"][group]["discussion"])
        if channel.guild.id != bot.settings.guild_id:
            raise ValueError("Class-X discussion must be in the original server")
        label = (
            "RANK PROPOSAL" if proposal.proposal_type == "rank" else proposal.proposal_type.upper()
        )
        await channel.send(
            f"<@{member.id}> You have vetoed proposal: {label}-{proposal.motion_number:04d}, please explain why.",
            allowed_mentions=discord.AllowedMentions(
                users=[discord.Object(id=member.id)],
                roles=False,
                everyone=False,
                replied_user=False,
            ),
        )
    except (PermissionError, ValueError, StaleRosterError):
        # Closure races and fresh role changes reject the reaction without reopening a ballot.
        return
    except (discord.HTTPException, SQLAlchemyError):
        log.warning("Veto reaction processing or explanation notification could not be confirmed")
