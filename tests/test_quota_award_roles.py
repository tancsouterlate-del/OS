from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock

import pytest

from tanos.quota_award_roles import AwardRoleError, AwardRoles
from tanos.quota_post_ui import MEMBER_AWARD_ROLE as MEMBER
from tanos.quota_post_ui import NCO_AWARD_ROLE as NCO
from tanos.quota_post_ui import award_winners


class Role:
    def __init__(self, identifier, position):
        self.id, self.position, self.managed = identifier, position, False

    def __ge__(self, other):
        return self.position >= other.position

    def is_default(self):
        return False


def member(uid, roles=()):
    return S(id=uid, bot=False, roles=list(roles), add_roles=AsyncMock(), remove_roles=AsyncMock())


class Members:
    def __init__(self, values):
        self.values = values

    def __aiter__(self):
        async def generate():
            for value in self.values:
                yield value

        return generate()


def environment():
    roles = [Role(MEMBER, 8), Role(NCO, 9)]
    me = S(id=99, guild_permissions=S(manage_roles=True), top_role=Role(999, 27))
    old = member(10, roles)
    first, second = member(11), member(12)
    members = {99: me, 10: old, 11: first, 12: second}
    guild = S(
        fetch_roles=AsyncMock(return_value=roles),
        fetch_member=AsyncMock(side_effect=lambda uid: members[uid]),
        fetch_members=Mock(side_effect=lambda **kwargs: Members([old, first, second])),
    )
    link = S(
        reverse_lookup=AsyncMock(side_effect=lambda uid: [uid + 10]),
        lookup=AsyncMock(side_effect=lambda uid: uid - 10),
    )
    service = AwardRoles(S(user=S(id=99)), link)
    winners = {MEMBER: [{"uid": 1, "username": "First"}], NCO: [{"uid": 2, "username": "Second"}]}
    return service, guild, winners, roles, old, first, second, me


async def test_replace_both_award_roles_without_touching_other_roles():
    service, guild, winners, roles, old, first, second, _me = environment()
    plan = await service.prepare(guild, winners)
    old.remove_roles.assert_not_awaited()
    first.add_roles.assert_not_awaited()
    await service.apply(plan)
    assert old.remove_roles.await_count == 2
    first.add_roles.assert_awaited_once_with(
        roles[0], reason="Weekly award replacement by /quota-post", atomic=True
    )
    second.add_roles.assert_awaited_once_with(
        roles[1], reason="Weekly award replacement by /quota-post", atomic=True
    )


async def test_ambiguous_identity_prevents_any_role_changes():
    service, guild, winners, _roles, old, first, _second, _me = environment()
    service.bloxlink.reverse_lookup.return_value = [11, 12]
    service.bloxlink.reverse_lookup.side_effect = None
    service.bloxlink.lookup.side_effect = None
    service.bloxlink.lookup.return_value = 1
    with pytest.raises(AwardRoleError, match="uniquely verify"):
        await service.prepare(guild, winners)
    old.remove_roles.assert_not_awaited()
    first.add_roles.assert_not_awaited()


async def test_permissions_prevent_changes_and_no_winner_clears_previous_roles():
    service, guild, winners, _roles, old, first, _second, me = environment()
    me.guild_permissions.manage_roles = False
    with pytest.raises(AwardRoleError, match="Manage Roles"):
        await service.prepare(guild, winners)
    service.bloxlink.reverse_lookup.assert_not_awaited()
    me.guild_permissions.manage_roles = True
    plan = await service.prepare(guild, {MEMBER: [], NCO: []})
    await service.apply(plan)
    assert old.remove_roles.await_count == 2
    first.add_roles.assert_not_awaited()


def test_awards_have_separate_rank_pools_and_weight_events_more_than_time():
    people = {
        1: {"username": "Guard", "rank": "Guard"},
        2: {"username": "Events", "rank": "Senior Guard"},
        3: {"username": "Time", "rank": "Master Guard"},
        4: {"username": "Tie", "rank": "Master Guard"},
        5: {"username": "Officer", "rank": "Captain"},
    }

    def activity(seconds, events):
        return S(weekly=seconds, orientation=events, trainings=0, onsite=0, attempts=0)

    snapshot = {
        1: activity(600, 0),
        2: activity(1800, 2),
        3: activity(3600, 1),
        4: activity(1800, 2),
        5: activity(999999, 999),
    }
    layouts = {"MF Roster": {"entries": {p["username"].casefold(): {} for p in people.values()}}}
    winners = award_winners(people, snapshot, layouts)
    assert [row["uid"] for row in winners[MEMBER]] == [1]
    assert {row["uid"] for row in winners[NCO]} == {2, 4}


async def test_reconciliation_keeps_existing_winners_without_role_churn():
    service, guild, winners, roles, old, first, second, _me = environment()
    first.roles = [roles[0]]
    second.roles = [roles[1]]
    old.roles = []
    plan = await service.prepare(guild, winners)
    await service.apply(plan)
    old.remove_roles.assert_not_awaited()
    first.remove_roles.assert_not_awaited()
    first.add_roles.assert_not_awaited()
    second.add_roles.assert_not_awaited()


async def test_missing_verification_leaves_old_roles_untouched():
    service, guild, winners, _roles, old, first, _second, _me = environment()
    service.bloxlink.reverse_lookup.side_effect = None
    service.bloxlink.reverse_lookup.return_value = []
    with pytest.raises(AwardRoleError):
        await service.prepare(guild, winners)
    old.remove_roles.assert_not_awaited()
    first.add_roles.assert_not_awaited()
