"""Read-only missing-voter reports scoped to the current proposal stage and audience."""

import logging
import re
import uuid

import discord
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from tanos.config import AREA_ROLES
from tanos.models import Proposal, ProposalPost, Vote
from tanos.policy import permissions
from tanos.proposal_display import AREA_NAMES
from tanos.voting import StaleRosterError, required_voters

log = logging.getLogger(__name__)


def proposal_selector(reference, guild_id):
    reference = reference.strip().strip("<>")
    link = re.fullmatch(
        r"https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)", reference
    )
    if link:
        if int(link[1]) != guild_id:
            raise ValueError("Use a proposal from the Board of Advisors server.")
        return (ProposalPost.channel_id == int(link[2])) & (ProposalPost.message_id == int(link[3]))
    try:
        identifier = uuid.UUID(reference)
    except ValueError:
        code = re.fullmatch(r"([A-Za-z][A-Za-z -]{0,31})-(\d{1,15})", reference)
        if not code or int(code[2]) == 0:
            raise ValueError(
                "Enter a proposal code such as MOTION-0001 or its current Discord message link."
            ) from None
        kind = re.sub(r"[ -]+", "-", code[1].strip().lower())
        if kind == "rank-proposal":
            kind = "rank"
        return (Proposal.proposal_type == kind) & (Proposal.motion_number == int(code[2]))
    return Proposal.id == identifier


async def find_current_proposal(session, reference, guild_id):
    row = (
        await session.execute(
            select(Proposal, ProposalPost)
            .join(ProposalPost)
            .where(
                Proposal.guild_id == guild_id,
                ProposalPost.state == "posted",
                proposal_selector(reference, guild_id),
            )
        )
    ).one_or_none()
    if row is None:
        raise ValueError(
            "No accessible proposal was found. Use its code or current voting message link."
        )
    return row


async def missing_voter_ids(session, proposal, roster):
    stage = "main_boa" if proposal.area == "main_boa" else "initial"
    required = required_voters(proposal.area, roster)
    voted = (
        set(
            await session.scalars(
                select(Vote.voter_id).where(
                    Vote.proposal_id == proposal.id,
                    Vote.stage == stage,
                    Vote.choice.in_(["yes", "no"]),
                )
            )
        )
        & required
    )
    return required, voted, required - voted


def report_messages(proposal, receipt, required, voted, missing):
    label = (
        f"{proposal.proposal_type.upper()}-{proposal.motion_number:04d}"
        if proposal.motion_number
        else "Proposal"
    )
    link = f"https://discord.com/channels/{proposal.guild_id}/{receipt.channel_id}/{receipt.message_id}"
    heading = (
        f"**Missing votes — {label}**\n{AREA_NAMES[proposal.area]} · [Jump to proposal]({link})"
    )
    if proposal.status != "submitted":
        return [heading + f"\nVoting is closed ({proposal.status}). No votes are outstanding."]
    if not required:
        return [heading + "\nNo eligible voters are currently assigned. Voting remains open."]
    summary = f"\n**{len(voted)}/{len(required)}** eligible members voted. **{len(missing)}** still need to vote."
    if not missing:
        return [
            heading
            + summary
            + "\nEveryone currently required has voted; the bot will process the result."
        ]
    messages, current = [], heading + summary
    for uid in sorted(missing):
        line = f"\n- <@{uid}>"
        if len(current) + len(line) > 1900:
            messages.append(current)
            current = heading + " (continued)" + line
        else:
            current += line
    messages.append(current)
    return messages


async def show_missing_votes(bot, interaction, reference):
    if interaction.guild_id != bot.settings.guild_id or interaction.user.bot:
        await interaction.response.send_message(
            "Use this command in the Board of Advisors server.", ephemeral=True
        )
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        async with bot.voting.lock:
            roster, revision = await bot.voting.roster()
            async with bot.databases.primary_sessions() as session:
                proposal, receipt = await find_current_proposal(
                    session, reference, bot.settings.guild_id
                )
                member = await interaction.guild.fetch_member(interaction.user.id)
                roles = {role.id for role in member.roles}
                if roster.get(member.id) != roles:
                    raise StaleRosterError("Your membership changed while checking; try again.")
                access = permissions(proposal.area, roles, AREA_ROLES[proposal.area])
                channel = await bot.fetch_channel(receipt.channel_id)
                if channel.guild.id != bot.settings.guild_id:
                    raise PermissionError("Cannot access this proposal.")
                visible = channel.permissions_for(member)
                if (
                    not visible.view_channel
                    or not visible.read_message_history
                    or not (access.vote or access.propose or access.veto)
                ):
                    raise PermissionError(
                        "Your current roles do not permit viewing this proposal's voting report."
                    )
                required, voted, missing = await missing_voter_ids(session, proposal, roster)
                messages = report_messages(proposal, receipt, required, voted, missing)
            if revision != bot.voting.membership_revision:
                raise StaleRosterError("Server membership changed while checking; try again.")
        for message in messages:
            await interaction.followup.send(
                message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
            )
    except (ValueError, PermissionError, StaleRosterError) as error:
        await interaction.followup.send(str(error), ephemeral=True)
    except (discord.HTTPException, discord.ClientException, SQLAlchemyError):
        log.warning("Missing-vote report could not be verified")
        await interaction.followup.send(
            "Could not verify complete current membership and votes. Try again later.",
            ephemeral=True,
        )
