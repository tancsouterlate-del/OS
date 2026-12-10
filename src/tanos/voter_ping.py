import logging

import discord

from tanos.policy import REPRESENTATIVE

log = logging.getLogger(__name__)


async def ping_representatives(channel):
    """Best-effort notification; failure must not invalidate proposal delivery."""
    try:
        await channel.send(
            f"<@&{REPRESENTATIVE}>",
            allowed_mentions=discord.AllowedMentions(
                roles=[discord.Object(id=REPRESENTATIVE)],
                users=False,
                everyone=False,
                replied_user=False,
            ),
            delete_after=2,
        )
    except discord.HTTPException:
        log.warning("Representative notification failed in channel %s", channel.id)
