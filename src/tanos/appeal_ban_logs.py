"""Exact subject matching in the configured staff-maintained game ban log."""

import asyncio
import re

import discord


def matches_subject(text, discord_id, identity):
    lines = [
        line.strip().lstrip("> ").replace("`", "").replace("**", "")
        for line in text.splitlines()
        if line.strip()
    ]
    if not lines:
        return False
    # Ignore reasons, evidence, screenshots and references to unrelated people.
    header = lines[0]
    if header.casefold().startswith("format"):
        return False
    subject = [header]
    for line in lines[1:]:
        if re.match(
            r"(?:discord(?:\s*(?:user|account))?\s*(?:id)?|roblox\s*(?:user)?\s*id|user\s*id)\s*:",
            line,
            re.IGNORECASE,
        ):
            subject.append(line)
        else:
            break
    value = "\n".join(subject)
    discord_ids = {int(n) for n in re.findall(r"(?<!\w)(\d{17,22})(?!\w)", value)}
    if discord_ids:
        return discord_id in discord_ids
    if identity.get("identity_status") != "linked":
        return False
    roblox_id = identity.get("roblox_user_id")
    ids = {int(n) for n in re.findall(r"(?<!\w)(\d{1,16})(?!\w)", value)}
    if ids:
        # An explicit, different subject ID overrides a matching name.
        return roblox_id in ids
    username = identity.get("username", "")
    # Support aliases separated by / or |, without matching a substring.
    names = re.findall(
        r"[A-Za-z0-9_]+",
        re.sub(r"^(?:username|user|roblox username)\s*:", "", header, flags=re.IGNORECASE),
    )
    return bool(username) and username.casefold() in {name.casefold() for name in names}


async def ban_log_snapshot(bot, config, discord_id, identity):
    async def lookup():
        channel = await bot.fetch_channel(config["channel_id"])
        if channel.guild.id != config["guild_id"]:
            return {"ban_log_status": "unavailable"}
        count = 0
        async for message in channel.history(limit=2001, oldest_first=False):
            count += 1
            if count > 2000:
                return {"ban_log_status": "incomplete"}
            if matches_subject(message.content, discord_id, identity):
                return {
                    "ban_date": discord.utils.format_dt(message.created_at, style="F"),
                    "ban_log_status": "matched",
                    "ban_log_url": f"https://discord.com/channels/{config['guild_id']}/{channel.id}/{message.id}",
                    "ban_log_message_id": message.id,
                    "ban_log_posted_at": message.created_at.isoformat(),
                }
        return {"ban_log_status": "no_match"}

    try:
        return await asyncio.wait_for(lookup(), timeout=20)
    except (discord.HTTPException, TimeoutError, KeyError, TypeError, AttributeError):
        return {"ban_log_status": "unavailable"}
