import aiohttp


async def roster(session, group_id=33089530):
    people = {}
    cursor = ""
    seen = set()
    while True:
        params = {"limit": 100, "sortOrder": "Asc"}
        if cursor:
            params["cursor"] = cursor
        async with session.get(
            f"https://groups.roblox.com/v1/groups/{group_id}/users",
            params=params,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            response.raise_for_status()
            data = await response.json()
        for item in data["data"]:
            user = item["user"]
            people[int(user["userId"])] = {
                "username": user["username"],
                "rank": item["role"]["name"],
                "rank_number": item["role"]["rank"],
            }
        cursor = data.get("nextPageCursor")
        if not cursor:
            break
        if cursor in seen:
            raise ValueError("Roblox returned a repeated pagination cursor")
        seen.add(cursor)
    if not people:
        raise ValueError("Roblox group roster was empty; quota check stopped")
    return people


async def resolve_username(session, username):
    async with session.post(
        "https://users.roblox.com/v1/usernames/users",
        json={"usernames": [username], "excludeBannedUsers": False},
        timeout=aiohttp.ClientTimeout(total=30),
    ) as response:
        response.raise_for_status()
        users = (await response.json())["data"]
    if len(users) != 1 or users[0]["name"].casefold() != username.casefold():
        raise ValueError("Could not resolve that exact current Roblox username")
    return int(users[0]["id"]), users[0]["name"]
