"""Remove this application's old global commands and replace Board guild commands."""

import asyncio

import discord

from tanos.bot import TanOSBot
from tanos.config import Settings


class CommandMaintenanceBot(TanOSBot):
    async def setup_hook(self):
        pass


async def refresh():
    bot = CommandMaintenanceBot(Settings.from_env())
    try:
        # Login only: do not start background workers or connect to the gateway.
        await discord.Client.login(bot, bot.settings.token)
        guild = discord.Object(id=bot.settings.guild_id)
        bot.tree.clear_commands(guild=guild)
        bot.tree.copy_global_to(guild=guild)
        commands = await bot.tree.sync(guild=guild)
        applications = await bot.tree.sync(
            guild=discord.Object(id=bot.promotions.config["discord_guild_id"])
        )
        bot.tree.clear_commands(guild=None)
        await bot.tree.sync()
        print("Kept server commands: " + ", ".join(command.name for command in commands))
        print("Community commands: " + ", ".join(command.name for command in applications))
        print("Removed this bot's old global commands.")
    finally:
        await bot.close()


if __name__ == "__main__":
    asyncio.run(refresh())
