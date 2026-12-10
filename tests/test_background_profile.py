from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as S
from unittest.mock import Mock

import aiohttp

from tanos.background_profile import (
    application_blacklist_status,
    discord_card,
    roblox_card,
    roblox_outline,
)


class Response:
    def __init__(self, status, data=None):
        self.status, self.data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.data


async def test_public_profile_collects_counts_without_credentials_and_respects_badge_denial():
    def reply(url, **kwargs):
        if url.startswith("https://users.roblox.com/"):
            return Response(
                200,
                {"id": 123, "name": "Player", "created": "2020-01-01T00:00:00Z", "isBanned": False},
            )
        if url.startswith("https://thumbnails.roblox.com/"):
            return Response(
                200,
                {
                    "data": [
                        {
                            "targetId": 123,
                            "state": "Completed",
                            "imageUrl": "https://tr.rbxcdn.com/avatar.png",
                        }
                    ]
                },
            )
        if url.startswith("https://badges.roblox.com/"):
            return Response(401)
        if "/friends/" in url:
            return Response(200, {"count": 0})
        if "/followers/" in url:
            return Response(200, {"count": 14})
        return Response(503)

    http = S(get=Mock(side_effect=reply))
    data = await roblox_outline(http, 123)
    assert data["profile"]["name"] == "Player"
    assert data["friends"] == 0 and data["followers"] == 14
    assert data["following"] is None and data["badges"] is None
    assert data["avatar_url"] == "https://tr.rbxcdn.com/avatar.png"
    assert roblox_card(123, data).thumbnail.url == data["avatar_url"]
    for call in http.get.call_args_list:
        assert "headers" not in call.kwargs
        assert call.kwargs["allow_redirects"] is False


async def test_network_failures_and_mismatched_identity_do_not_create_false_data():
    http = S(get=Mock(side_effect=aiohttp.ClientConnectionError()))
    data = await roblox_outline(http, 123)
    assert all(value is None for value in data.values())
    http.get.side_effect = None
    http.get.return_value = Response(200, {"id": 999, "count": False})
    data = await roblox_outline(http, 123)
    assert data["profile"] is None and data["friends"] is None


def test_roblox_outline_fields_show_real_zero_and_unknown_without_false_clearance():
    now = datetime(2026, 11, 1, tzinfo=UTC)
    data = {
        "profile": {
            "id": 123,
            "name": "Player",
            "created": (now - timedelta(days=42)).isoformat(),
            "isBanned": False,
        },
        "friends": 0,
        "followers": 14,
        "following": None,
        "badges": None,
    }
    card = roblox_card(123, data, now=now)
    fields = {field.name: field.value for field in card.fields}
    assert card.url == "https://www.roblox.com/users/123/profile"
    assert fields["Account age"] == "42 days" and fields["Friends"] == "0"
    assert fields["Following"] == fields["Badges"] == "Unavailable"
    assert fields["Roblox ban status"] == "False"
    assert fields["Rayward"] == "Unchecked"
    assert fields["DevForum"] == "Not verified"
    unknown = {field.name: field.value for field in roblox_card(123, {}).fields}
    assert unknown["Roblox ban status"] == "Unavailable"
    assert len(card) < 6000


def test_discord_information_uses_actual_member_data():
    member = S(
        id=476814540307431434,
        name="discorduser",
        display_name="Community Name",
        created_at=datetime(2018, 9, 25, tzinfo=UTC),
        display_avatar=S(url="https://cdn.discordapp.com/avatar.png"),
    )
    card = discord_card(member)
    fields = {field.name: field.value for field in card.fields}
    assert fields["Username"] == "discorduser"
    assert fields["Community display name"] == "Community Name"
    assert fields["Mention"] == "<@476814540307431434>"
    assert card.thumbnail.url == member.display_avatar.url


def test_application_records_are_labeled_as_tanos_only_and_failures_remain_unknown():
    records = {"123": {"roblox_id": 42}}
    controller = S(blacklist=lambda: records)
    assert application_blacklist_status(controller, 123, None).startswith("Listed")
    assert application_blacklist_status(controller, 999, 42).startswith("Listed")
    assert "No matching entry" in application_blacklist_status(controller, 999, 43)
    assert application_blacklist_status(S(), 123, 42) == "Unavailable"
    controller.blacklist = Mock(side_effect=ValueError("Invalid file"))
    assert application_blacklist_status(controller, 999, 43) == "Unavailable"
