import asyncio
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch

import pytest

from tanos.quota_post_ui import QUOTA_NOTIFY_ROLES, member_award_lines, quota_post_messages
from tanos.quota_ui import Quotas


@pytest.fixture(autouse=True)
def award_role_service():
    with patch("tanos.quota_ui.AwardRoles") as service:
        service.return_value.prepare = AsyncMock()
        service.return_value.apply = AsyncMock()
        yield service


def activity(seconds=0, events=0, attempts=0):
    return S(weekly=seconds, orientation=events, trainings=0, onsite=0, attempts=attempts)


def test_full_roster_sections_time_events_and_exemptions():
    people = {
        1: {"username": "Commander1", "rank": "Commander"},
        2: {"username": "Officer1", "rank": "Security Supervisor"},
        3: {"username": "Nco1", "rank": "Senior Guard"},
        4: {"username": "Guard1", "rank": "Guard"},
        5: {"username": "Exempt1", "rank": "Master Guard"},
    }
    snapshot = {
        1: activity(1800, 1),
        2: activity(1800, 0, 2),
        3: activity(1799, 0, 1),
        4: activity(1800),
    }
    text = "\n".join(
        quota_post_messages(people, snapshot, {"exempt1"}, "Week of October 12–18, 2026")
    )
    assert "# QUOTA CHECK - WEEK OF OCTOBER 12–18, 2026" in text
    for name in ["OFFICER CORPS", "NON-COMMISSIONED OFFICERS", "LOW RANK"]:
        assert f"**[{name}]**" in text
    assert "Commander1" not in text
    assert "DIRECTORATE" not in text
    assert "Officer1 - Security Supervisor | 30 minutes | Pass | 0 - 2 | Pass" in text
    assert "Nco1 - Senior Guard | 29.9833 minutes | Fail | 0 - 1 | Fail" in text
    assert "Guard1 - Guard | 30 minutes | Pass\n" in text
    assert "Exempt1 - Master Guard | 0 minutes | *Exempt* | 0 - 0 | *Exempt*" in text
    assert "XP" not in text and "OVERTIME" not in text


def test_long_posts_split_without_losing_or_repeating_members():
    people = {i: {"username": f"Guard{i:04}", "rank": "Guard"} for i in range(300)}
    messages = quota_post_messages(people, {}, set(), "Week")
    assert len(messages) > 1
    assert all(len(message) <= 2000 for message in messages)
    text = "\n".join(messages)
    for person in people.values():
        assert text.count(person["username"] + " - ") == 1


def cog():
    obj = object.__new__(Quotas)
    obj.ready = True
    obj.bot = S(promotions=S(bloxlink=None))
    obj.authorized = AsyncMock(return_value=True)
    obj.refresh = AsyncMock()
    obj.catch_up = AsyncMock()
    obj.exempt_names = AsyncMock(return_value=set())
    obj.people = {1: {"username": "Guard1", "rank": "Guard"}}
    obj.layouts = {"MF Roster": {"entries": {"guard1": {}}}, "TFD Roster": {"entries": {}}}
    obj.db = S(
        snapshot=AsyncMock(return_value={}),
        state=AsyncMock(return_value=S(started="2026-10-12T15:00:00+00:00")),
        reset=AsyncMock(),
    )
    obj.workflow = asyncio.Lock()
    return obj


def interaction():
    return S(
        guild=S(id=1120366293304999936),
        response=S(send_message=AsyncMock(), defer=AsyncMock()),
        channel=S(send=AsyncMock()),
        followup=S(send=AsyncMock()),
    )


async def test_officer_command_posts_publicly_without_resetting():
    obj, source = cog(), interaction()
    await Quotas.quota_post.callback(obj, source)
    source.channel.send.assert_awaited_once()
    assert "Guard1 - Guard" in source.channel.send.call_args.args[0]
    assert source.channel.send.call_args.kwargs["allowed_mentions"].everyone is False
    obj.db.reset.assert_not_awaited()


async def test_unauthorized_and_incomplete_data_cannot_post():
    obj, source = cog(), interaction()
    obj.authorized.return_value = False
    await Quotas.quota_post.callback(obj, source)
    source.channel.send.assert_not_awaited()
    obj.refresh.assert_not_awaited()
    obj.authorized.return_value = True
    obj.refresh.side_effect = RuntimeError("Unavailable")
    await Quotas.quota_post.callback(obj, source)
    source.channel.send.assert_not_awaited()
    obj.db.reset.assert_not_awaited()


def test_weekly_awards_group_membership_ties_and_officer_exclusions():
    people = {
        1: {"username": "Alpha", "rank": "Guard"},
        2: {"username": "Beta", "rank": "Senior Guard"},
        3: {"username": "Officer", "rank": "Captain"},
        4: {"username": "Director", "rank": "Commander"},
        5: {"username": "Tactical", "rank": "TFD"},
        6: {"username": "NoRoster", "rank": "Guard"},
    }
    snapshot = {
        1: activity(3600),
        2: activity(3600),
        3: activity(99999),
        4: activity(99999),
        5: activity(1800),
        6: activity(99999),
    }
    layouts = {
        "MF Roster": {"entries": {"alpha": {}, "beta": {}, "officer": {}, "director": {}}},
        "TFD Roster": {"entries": {"tactical": {}}},
    }
    text = "\n".join(member_award_lines(people, snapshot, layouts))
    assert "Alpha" in text and "Beta" in text
    assert "Tactical" not in text and "TFD Member of the Month" not in text
    assert "60 minutes" in text
    assert "Officer" not in text and "Director" not in text and "NoRoster" not in text
    text = "\n".join(member_award_lines(people, {}, layouts))
    assert text.count("No eligible member has logged activity") == 2


def test_many_tied_awards_split_within_discord_limits():
    people = {i: {"username": f"Guard{i:04}", "rank": "Guard"} for i in range(100)}
    snapshot = {uid: activity(1800) for uid in people}
    entries = {p["username"].casefold(): {} for p in people.values()}
    lines = member_award_lines(
        people, snapshot, {"MF Roster": {"entries": entries}, "TFD Roster": {"entries": {}}}
    )
    messages = quota_post_messages(people, snapshot, set(), "Week", award_lines=lines)
    assert all(len(message) <= 2000 for message in messages)
    assert "\n".join(messages).count(" — 30 minutes") == 100
    assert "roblox.com/users" not in "\n".join(messages)


async def test_activity_post_only_main_force_preserves_tfd_tracking_without_award():
    obj, source = cog(), interaction()
    obj.people[2] = {"username": "Tactical", "rank": "TFD"}
    obj.people[3] = {"username": "Unlisted", "rank": "Guard"}
    obj.layouts["TFD Roster"]["entries"]["tactical"] = {}
    obj.db.snapshot.return_value = {1: activity(1800), 2: activity(3600), 3: activity(99999)}
    await Quotas.quota_post.callback(obj, source)
    text = "\n".join(call.args[0] for call in source.channel.send.call_args_list)
    assert "Guard1 - Guard" in text
    assert "Tactical - TFD" not in text
    assert "Unlisted" not in text
    assert "[Tactical](https://www.roblox.com/users/2/profile)" not in text
    assert set(obj.people) == {1, 2, 3}
    assert set(obj.quota_people()) == {1}
    obj.layouts["MF Roster"]["entries"] = {"tactical": {}}
    assert set(obj.quota_people()) == {2}


async def test_report_send_failure_does_not_change_award_roles(award_role_service):
    obj, source = cog(), interaction()
    source.channel.send.side_effect = RuntimeError("Cannot send")
    await Quotas.quota_post.callback(obj, source)
    award_role_service.return_value.prepare.assert_awaited_once()
    award_role_service.return_value.apply.assert_not_awaited()


async def test_successful_report_replaces_award_roles(award_role_service):
    obj, source = cog(), interaction()
    await Quotas.quota_post.callback(obj, source)
    award_role_service.return_value.apply.assert_awaited_once()


async def test_award_mentions_ping_only_verified_winners(award_role_service):
    obj, source = cog(), interaction()
    obj.db.snapshot.return_value = {1: activity(1800)}

    async def prepare(guild, winners):
        for rows in winners.values():
            for row in rows:
                row["discord_id"] = 123456789

    award_role_service.return_value.prepare.side_effect = prepare
    await Quotas.quota_post.callback(obj, source)
    call = source.channel.send.call_args
    assert "<@123456789>" in call.args[0]
    assert "roblox.com/users" not in call.args[0]
    mentions = call.kwargs["allowed_mentions"]
    assert [user.id for user in mentions.users] == [123456789]
    assert {role.id for role in mentions.roles} == set(QUOTA_NOTIFY_ROLES)
    assert mentions.everyone is False


def test_notify_roles_appear_once_at_bottom_of_split_report():
    people = {uid: {"username": f"Guard{uid:04}", "rank": "Guard"} for uid in range(150)}
    messages = quota_post_messages(people, {}, set(), "Week")
    footer = " ".join(f"<@&{rid}>" for rid in QUOTA_NOTIFY_ROLES)
    assert messages[-1].endswith(footer)
    assert all(len(message) <= 2000 for message in messages)
    for rid in QUOTA_NOTIFY_ROLES:
        assert "\n".join(messages).count(f"<@&{rid}>") == 1
