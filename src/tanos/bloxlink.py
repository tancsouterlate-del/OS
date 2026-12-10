from aiohttp import ClientTimeout


class Bloxlink:
    """Guild-specific selected Roblox account, from Bloxlink's authenticated API."""

    def __init__(self, http, guild_id, key):
        self.http, self.guild_id, self.key = http, guild_id, key

    async def lookup(self, discord_id):
        url = (
            f"https://api.blox.link/v4/public/guilds/{self.guild_id}/discord-to-roblox/{discord_id}"
        )
        async with self.http.get(
            url, headers={"Authorization": self.key}, timeout=ClientTimeout(total=30)
        ) as response:
            if response.status == 404:
                raise PermissionError(
                    "Verify your Roblox account with Bloxlink in this server first"
                )
            if response.status != 200:
                raise RuntimeError(f"Bloxlink account lookup unavailable (HTTP {response.status})")
            data = await response.json()
        identifier = data.get("robloxID")
        if not isinstance(identifier, (str, int)) or isinstance(identifier, bool):
            raise PermissionError("No verified Roblox account found; verify with Bloxlink first")
        try:
            identifier = int(identifier)
        except (ValueError, TypeError) as error:
            raise RuntimeError("Bloxlink returned an invalid account identifier") from error
        if not 0 < identifier < 2**63:
            raise RuntimeError("Bloxlink returned an invalid account identifier")
        return identifier

    async def reverse_lookup(self, roblox_id):
        """Return verified Discord candidates; callers must check current membership."""
        url = (
            f"https://api.blox.link/v4/public/guilds/{self.guild_id}/roblox-to-discord/{roblox_id}"
        )
        async with self.http.get(
            url, headers={"Authorization": self.key}, timeout=ClientTimeout(total=30)
        ) as response:
            if response.status == 404:
                return []
            if response.status != 200:
                raise RuntimeError(f"Bloxlink reverse lookup unavailable (HTTP {response.status})")
            data = await response.json()
        identifiers = data.get("discordIDs")
        if not isinstance(identifiers, list):
            raise TypeError("Bloxlink returned an invalid Discord account list")
        result = set()
        for identifier in identifiers:
            if isinstance(identifier, bool) or not isinstance(identifier, (str, int)):
                raise TypeError("Bloxlink returned an invalid Discord identifier")
            try:
                value = int(identifier)
            except (ValueError, TypeError) as error:
                raise RuntimeError("Bloxlink returned an invalid Discord identifier") from error
            if not 0 < value < 2**63:
                raise RuntimeError("Bloxlink returned an invalid Discord identifier")
            result.add(value)
        return sorted(result)
