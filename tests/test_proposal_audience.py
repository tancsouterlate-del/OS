from types import SimpleNamespace as S
from unittest.mock import AsyncMock

import pytest

from tanos.config import AREA_ROLES
from tanos.policy import ADMINISTRATOR, OVERWATCH, REPRESENTATIVE
from tanos.proposal_audience import require_oversight_access, require_secret_audience


def channel_with_access(extra_visible=None, public=False):
    ids = [1, AREA_ROLES["security"], ADMINISTRATOR, OVERWATCH, REPRESENTATIVE]
    roles = [S(id=value, permissions=S(view_channel=False, administrator=False)) for value in ids]
    allows = {AREA_ROLES["security"], ADMINISTRATOR, OVERWATCH}
    if extra_visible:
        allows.add(extra_visible)

    def overwrite(role):
        return S(view_channel=public if role.id == 1 else (True if role.id in allows else None))

    guild = S(id=1, fetch_roles=AsyncMock(return_value=roles))
    return S(guild=guild, overwrites_for=overwrite, overwrites={})


async def test_secret_allows_department_administrator_and_class_x():
    await require_secret_audience(channel_with_access(), "security", S(id=2, roles=[]))


@pytest.mark.parametrize(
    "channel", [channel_with_access(public=True), channel_with_access(extra_visible=REPRESENTATIVE)]
)
async def test_secret_blocks_public_or_unrelated_role(channel):
    with pytest.raises(ValueError):
        await require_secret_audience(channel, "security", S(id=2, roles=[]))


async def test_oversight_access_required_for_all_proposals():
    channel = channel_with_access()
    await require_oversight_access(channel)
    original = channel.overwrites_for
    channel.overwrites_for = lambda role: (
        S(view_channel=False) if role.id == OVERWATCH else original(role)
    )
    with pytest.raises(ValueError, match="Class-X"):
        await require_oversight_access(channel)


async def test_secret_blocks_unrelated_explicit_member_access():
    channel = channel_with_access()

    class Target:
        id = 999

    channel.overwrites = {Target(): S(view_channel=True)}
    channel.guild.fetch_member = AsyncMock(return_value=S(roles=[]))
    with pytest.raises(ValueError, match="member access"):
        await require_secret_audience(channel, "security", S(id=2, roles=[]))
