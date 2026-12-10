"""Cookie-authenticated removal scoped exclusively to the Security Corps group."""

import os

import aiohttp

SC_GROUP_ID = 33089530
COOKIE_VARIABLES = (
    "ROBLOX_SESSION_COOKIE",
    "ROBLOX_COOKIE",
    "ROBLOSECURITY",
    "ROBLOX_SECURITY_COOKIE",
)


class ExileError(RuntimeError):
    pass


class ExileUncertain(ExileError):
    pass


class Exiler:
    def __init__(self, http):
        self.http = http

    def cookie(self):
        value = next(
            (os.environ[name].strip() for name in COOKIE_VARIABLES if os.getenv(name, "").strip()),
            "",
        )
        if not value:
            raise ExileError(
                "No Roblox session cookie is configured. Group removal and roster deletion were not performed."
            )
        value = value.removeprefix(".ROBLOSECURITY=")
        if "\r" in value or "\n" in value or ";" in value:
            raise ExileError("The Roblox cookie configuration must contain only its value.")
        return value

    async def group_rank(self, uid):
        cursor, seen = "", set()
        while True:
            async with self.http.get(
                f"https://groups.roblox.com/v2/users/{uid}/groups/roles",
                params={"cursor": cursor},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                if response.status != 200:
                    raise ExileError(
                        "Could not verify Roblox group membership. No roster rows were deleted."
                    )
                data = await response.json()
            for entry in data["data"]:
                if entry["group"]["id"] == SC_GROUP_ID:
                    roles = entry.get("roles") or [entry["role"]]
                    return max(role["rank"] for role in roles)
            cursor = data.get("nextPageCursor")
            if not cursor:
                return 0
            if cursor in seen:
                raise ExileError("Roblox returned incomplete membership information.")
            seen.add(cursor)

    async def preflight(self, uid):
        target_rank = await self.group_rank(uid)
        if not target_rank:
            return False
        async with self.http.get(
            "https://users.roblox.com/v1/users/authenticated",
            headers={"Cookie": ".ROBLOSECURITY=" + self.cookie()},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status != 200:
                raise ExileError(
                    "The configured Roblox session could not authenticate. No roster rows were deleted."
                )
            account = await response.json()
        if account["id"] == uid:
            raise ExileError("The bot cannot discharge its own Roblox account.")
        bot_rank = await self.group_rank(account["id"])
        if bot_rank <= target_rank:
            raise ExileError(
                "The Roblox bot must be in Security Corps and ranked above this member."
            )
        return True

    async def exile(self, uid):
        if not await self.preflight(uid):
            return
        headers = {"Cookie": ".ROBLOSECURITY=" + self.cookie()}
        try:
            for attempt in range(2):
                async with self.http.delete(
                    f"https://groups.roblox.com/v1/groups/{SC_GROUP_ID}/users/{uid}",
                    headers=headers,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as response:
                    token = response.headers.get("x-csrf-token")
                    if response.status == 403 and token and attempt == 0:
                        headers["x-csrf-token"] = token
                        continue
                    if response.status >= 500:
                        raise ExileUncertain(
                            "Roblox's exile response is uncertain; group absence must be verified before roster deletion."
                        )
                    if response.status not in {200, 204, 404}:
                        raise ExileError(
                            f"Roblox rejected group removal (HTTP {response.status}). Check the session and exile permission. No roster rows were deleted."
                        )
                    break
            try:
                remaining = await self.group_rank(uid)
            except ExileError as error:
                raise ExileUncertain(
                    "Group removal needs membership verification. No roster rows were deleted."
                ) from error
            if remaining:
                raise ExileUncertain(
                    "Roblox removal is awaiting verification. No roster rows were deleted."
                )
        except (aiohttp.ClientError, TimeoutError) as error:
            raise ExileUncertain(
                "Roblox removal could not be confirmed. No roster rows were deleted."
            ) from error
