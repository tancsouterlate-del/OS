from datetime import UTC, datetime
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import discord

from tanos.appeal_ban_logs import ban_log_snapshot, matches_subject

IDENTITY = {"identity_status": "linked", "username": "Freak555554", "roblox_user_id": 7716276822}
DISCORD = 123456789012345678
CONFIG = {"guild_id": 10, "channel_id": 20}


def test_screenshot_roblox_id_matches_verified_identity():
    assert matches_subject("Freak555554 | 7716276822\nBlacklist/pban\nReason", DISCORD, IDENTITY)
    assert not matches_subject("Freak555554 | 9999999999\nBlacklist/pban", DISCORD, IDENTITY)


def test_exact_discord_id_without_bloxlink_and_no_substrings():
    assert matches_subject(f"Discord ID: {DISCORD}\nBan", DISCORD, {})
    assert not matches_subject(f"Discord ID: {DISCORD}1\nBan", DISCORD, {})
    assert not matches_subject(f"Other user\nReason: mentioned {DISCORD}", DISCORD, IDENTITY)


def test_username_alias_and_digits_do_not_become_ids():
    assert matches_subject("OtherName/Freak555554\nBlacklist/pban", DISCORD, IDENTITY)
    assert not matches_subject("Freak555554Alt\nBlacklist/pban", DISCORD, IDENTITY)
    assert not matches_subject(
        "Freak555554\nBlacklist/pban",
        DISCORD,
        {"username": "Freak555554", "identity_status": "unverified"},
    )
    assert not matches_subject("FORMAT\nUsername: Freak555554", DISCORD, IDENTITY)


def test_explicit_discord_subject_takes_precedence_over_username():
    assert not matches_subject("Freak555554 | 999999999999999999\nBan", DISCORD, IDENTITY)


async def test_date_comes_from_newest_matching_post_with_source_link():
    posted = datetime(2026, 3, 6, 0, 16, tzinfo=UTC)

    async def history(**kwargs):
        assert kwargs["oldest_first"] is False
        yield S(id=30, content="Different user\nBan", created_at=posted)
        yield S(id=29, content="Freak555554 | 7716276822\nBlacklist/pban", created_at=posted)

    bot = S(fetch_channel=AsyncMock(return_value=S(id=20, guild=S(id=10), history=history)))
    result = await ban_log_snapshot(bot, CONFIG, DISCORD, IDENTITY)
    assert result["ban_log_status"] == "matched"
    assert result["ban_log_url"] == "https://discord.com/channels/10/20/29"
    assert result["ban_log_posted_at"] == posted.isoformat()
    assert result["ban_date"] == discord.utils.format_dt(posted, style="F")


async def test_unavailable_and_no_match_are_distinct():
    async def history(**kwargs):
        if False:
            yield

    bot = S(fetch_channel=AsyncMock(return_value=S(id=20, guild=S(id=10), history=history)))
    assert (await ban_log_snapshot(bot, CONFIG, DISCORD, IDENTITY))["ban_log_status"] == "no_match"
    bot.fetch_channel.side_effect = discord.Forbidden(
        S(status=403, reason="Forbidden"), "No access"
    )
    result = await ban_log_snapshot(bot, CONFIG, DISCORD, IDENTITY)
    assert result == {"ban_log_status": "unavailable"}
    assert "ban_date" not in result
