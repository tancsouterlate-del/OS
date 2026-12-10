"""Optional public group depth and collectible RAP evidence."""

import asyncio

from tanos.background_profile import public_json


async def collectibles(http, user_id):
    cursor, seen, total = "", set(), 0
    for _ in range(10):
        data = await public_json(
            http,
            f"https://inventory.roblox.com/v1/users/{user_id}/assets/collectibles",
            {"limit": 100, "sortOrder": "Asc", "cursor": cursor},
        )
        if not data or not isinstance(data.get("data"), list):
            return None
        for item in data["data"]:
            price = item.get("recentAveragePrice")
            if type(price) is not int or price < 0:
                return None
            total += price
        cursor = data.get("nextPageCursor")
        if not cursor:
            return total
        if cursor in seen:
            return None
        seen.add(cursor)
    return None


async def groups(http, user_id):
    data = await public_json(http, f"https://groups.roblox.com/v2/users/{user_id}/groups/roles")
    if not data or not isinstance(data.get("data"), list) or data.get("nextPageCursor"):
        return None
    entries = data["data"]
    if len(entries) > 100:
        return {"count": len(entries), "base_percent": None}
    gate = asyncio.Semaphore(5)

    async def base(entry):
        async with gate:
            roles = await public_json(
                http, f"https://groups.roblox.com/v1/groups/{entry['group']['id']}/roles"
            )
        if not roles or not isinstance(roles.get("roles"), list):
            return None
        ranks = [r.get("rank") for r in roles["roles"]]
        if any(type(r) is not int for r in ranks):
            return None
        ranks = [r for r in ranks if r > 0]
        held = entry.get("roles") or [entry.get("role")]
        if not ranks or any(
            not isinstance(r, dict) or type(r.get("rank")) is not int for r in held
        ):
            return None
        base_ids = {r["id"] for r in roles["roles"] if r.get("isBase") is True}
        if base_ids:
            return all(r.get("id") in base_ids for r in held)
        return max(r["rank"] for r in held) == min(ranks)

    async def all_bases():
        return await asyncio.gather(*(base(e) for e in entries))

    try:
        results = await asyncio.wait_for(all_bases(), timeout=12)
    except (TimeoutError, KeyError, TypeError, ValueError):
        results = [None]
    percent = None
    if entries and None not in results:
        percent = 100 * sum(results) / len(entries)
    return {"count": len(entries), "base_percent": percent}


async def alt_profile(http, user_id):
    async def bounded(coro):
        try:
            return await asyncio.wait_for(coro, timeout=15)
        except (TimeoutError, KeyError, TypeError, ValueError):
            return None

    membership, rap = await asyncio.gather(
        bounded(groups(http, user_id)), bounded(collectibles(http, user_id))
    )
    return {"groups": membership, "collectible_rap": rap}
