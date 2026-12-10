"""Public Roblox outline and private Discord profile cards for IOB checks."""

import asyncio
from datetime import UTC, datetime
from urllib.parse import urlsplit

import aiohttp
import discord


async def public_json(http, url, params=None):
    try:
        async with http.get(
            url, params=params, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=8)
        ) as response:
            if response.status != 200:
                return None
            data = await response.json()
            return data if isinstance(data, dict) else None
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None


async def visible_badges(http, user_id):
    cursor, seen, count = "", set(), 0
    for _ in range(5):
        data = await public_json(
            http,
            f"https://badges.roblox.com/v1/users/{user_id}/badges",
            {"limit": 100, "sortOrder": "Asc", "cursor": cursor},
        )
        if data is None or not isinstance(data.get("data"), list):
            return None
        count += len(data["data"])
        cursor = data.get("nextPageCursor")
        if not cursor:
            return str(count)
        if cursor in seen:
            return None
        seen.add(cursor)
    return f"{count}+ (partial)"


async def limited_badges(http, user_id):
    try:
        return await asyncio.wait_for(visible_badges(http, user_id), timeout=12)
    except TimeoutError:
        return None


async def roblox_outline(http, user_id):
    profile, friends, followers, following, badges, avatar = await asyncio.gather(
        public_json(http, f"https://users.roblox.com/v1/users/{user_id}"),
        public_json(http, f"https://friends.roblox.com/v1/users/{user_id}/friends/count"),
        public_json(http, f"https://friends.roblox.com/v1/users/{user_id}/followers/count"),
        public_json(http, f"https://friends.roblox.com/v1/users/{user_id}/followings/count"),
        limited_badges(http, user_id),
        public_json(
            http,
            "https://thumbnails.roblox.com/v1/users/avatar",
            {
                "userIds": str(user_id),
                "size": "150x150",
                "format": "Png",
                "isCircular": "false",
            },
        ),
    )

    def count(data):
        value = data.get("count") if data else None
        return value if type(value) is int and value >= 0 else None

    avatar_url = None
    images = (avatar or {}).get("data")
    for image in images if isinstance(images, list) else []:
        if not isinstance(image, dict):
            continue
        if image.get("targetId") != user_id or image.get("state") != "Completed":
            continue
        url = image.get("imageUrl")
        if isinstance(url, str):
            try:
                parsed = urlsplit(url)
            except ValueError:
                continue
            if (
                parsed.scheme == "https"
                and (parsed.hostname or "").endswith(".rbxcdn.com")
                and not parsed.username
            ):
                avatar_url = url
                break
    return {
        "profile": profile if profile and profile.get("id") == user_id else None,
        "friends": count(friends),
        "followers": count(followers),
        "following": count(following),
        "badges": badges,
        "avatar_url": avatar_url,
    }


def roblox_card(user_id, outline, clearance="Unchecked", now=None):
    card = discord.Embed(title="Roblox Profile", colour=0xE91E63)
    if user_id is None:
        card.description = "A verified Roblox profile could not be retrieved. See the rank field for the verification status."
        return card
    card.url = f"https://www.roblox.com/users/{user_id}/profile"
    if outline.get("avatar_url"):
        card.set_thumbnail(url=outline["avatar_url"])
    now = now or datetime.now(UTC)
    profile = outline.get("profile") or {}
    age = "Unavailable"
    try:
        created = datetime.fromisoformat(profile["created"])
        days = (now - created).days
        if days >= 0:
            age = f"{days:,} days"
    except (KeyError, ValueError, TypeError):
        pass
    banned = profile.get("isBanned")
    status = "True" if banned is True else "False" if banned is False else "Unavailable"
    fields = [
        ("Roblox name", profile.get("name") or "Unavailable"),
        ("Account age", age),
        ("Friends", outline.get("friends")),
        ("Followers", outline.get("followers")),
        ("Following", outline.get("following")),
        ("DevForum", "Not verified"),
        ("Badges", outline.get("badges")),
        ("Roblox ban status", status),
        ("Rayward", clearance),
    ]
    for name, value in fields:
        card.add_field(name=name, value="Unavailable" if value is None else str(value), inline=True)
    return card


def discord_card(member):
    card = discord.Embed(title="Discord Account Information", colour=0x5865F2)
    username = getattr(member, "name", "Unavailable")
    created = getattr(member, "created_at", None) or discord.utils.snowflake_time(member.id)
    fields = [
        ("Username", username),
        ("Discord ID", str(member.id)),
        ("Community display name", getattr(member, "display_name", username)),
        ("Account created", discord.utils.format_dt(created, style="F")),
        ("Mention", f"<@{member.id}>"),
    ]
    for name, value in fields:
        card.add_field(name=name, value=value, inline=True)
    avatar = getattr(member, "display_avatar", None)
    if avatar is not None:
        card.set_thumbnail(url=str(avatar.url))
    return card


def application_blacklist_status(controller, discord_id, roblox_id):
    reader = getattr(controller, "blacklist", None)
    if reader is None:
        return "Unavailable"
    try:
        records = reader()
        if not isinstance(records, dict):
            return "Unavailable"
        if str(discord_id) in records:
            return "Listed on the TanOS application blacklist"
        for record in records.values():
            if not isinstance(record, dict):
                return "Unavailable"
            if roblox_id is not None and record.get("roblox_id") == roblox_id:
                return "Listed on the TanOS application blacklist"
        if roblox_id is None:
            return "No matching Discord entry in the TanOS application blacklist; Roblox account not verified"
        return "No matching entry in the TanOS application blacklist"
    except (OSError, ValueError, TypeError, KeyError):
        return "Unavailable"
