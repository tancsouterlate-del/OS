from tanos.config import AREA_ROLES
from tanos.policy import ADMINISTRATOR, OVERWATCH


def role_can_view(channel, role, everyone):
    if role.permissions.administrator:
        return True
    visible = everyone.permissions.view_channel or role.permissions.view_channel
    everyone_override = channel.overwrites_for(everyone).view_channel
    if everyone_override is not None:
        visible = everyone_override
    role_override = channel.overwrites_for(role).view_channel
    if role_override is not None:
        visible = role_override
    return visible


async def require_oversight_access(channel):
    roles = await channel.guild.fetch_roles()
    everyone = next(role for role in roles if role.id == channel.guild.id)
    for role_id in (ADMINISTRATOR, OVERWATCH):
        role = next((role for role in roles if role.id == role_id), None)
        if role is None or not role_can_view(channel, role, everyone):
            raise ValueError(
                "Proposal channel must allow The Administrator and Class-X Overwatch to view it"
            )


async def require_secret_audience(channel, area, bot_member):
    roles = await channel.guild.fetch_roles()
    allowed_roles = {ADMINISTRATOR, OVERWATCH, AREA_ROLES[area]}
    allowed_roles.discard(None)
    allowed_roles.update(role.id for role in bot_member.roles if role.is_bot_managed())
    everyone = next(role for role in roles if role.id == channel.guild.id)
    everyone_overwrite = channel.overwrites_for(everyone)
    if (
        everyone.permissions.administrator
        or everyone_overwrite.view_channel is True
        or (everyone_overwrite.view_channel is None and everyone.permissions.view_channel)
    ):
        raise ValueError("Secret channel is visible to everyone; correct its permissions first")
    for role_id in {ADMINISTRATOR, OVERWATCH, AREA_ROLES[area]} - {None}:
        role = next((role for role in roles if role.id == role_id), None)
        if role is None or not role_can_view(channel, role, everyone):
            raise ValueError(
                "Secret channel must allow the department, The Administrator and Class-X Overwatch to view it"
            )
    for role in roles:
        if role.id in allowed_roles or role.permissions.administrator:
            continue  # Discord Administrator permission inherently bypasses channel ACLs.
        if role_can_view(channel, role, everyone):
            raise ValueError(
                "Secret channel grants access outside the department and oversight roles"
            )
    role_ids = {role.id for role in roles}
    for target, overwrite in channel.overwrites.items():
        if (
            target.id in role_ids
            or target.id == bot_member.id
            or overwrite.view_channel is not True
        ):
            continue
        member = await channel.guild.fetch_member(target.id)
        if not any(
            role.id in allowed_roles or role.permissions.administrator for role in member.roles
        ):
            raise ValueError("Secret channel has an unrelated member access exception")
