"""Verified, role-specific reconciliation after a successful public quota post."""

import discord

from tanos.quota_post_ui import AWARD_TITLES


class AwardRoleError(RuntimeError):
    pass


class AwardRoles:
    def __init__(self, bot, bloxlink):
        self.bot, self.bloxlink = bot, bloxlink

    async def prepare(self, guild, winners):
        if self.bloxlink is None:
            raise AwardRoleError(
                "Bloxlink verification is unavailable. Award roles were not changed."
            )
        roles = {role.id: role for role in await guild.fetch_roles()}
        me = await guild.fetch_member(self.bot.user.id)
        if not me.guild_permissions.manage_roles:
            raise AwardRoleError("TanOS needs Manage Roles permission for the award roles.")
        for role_id in AWARD_TITLES:
            role = roles.get(role_id)
            if role is None or role.managed or role.is_default() or role >= me.top_role:
                raise AwardRoleError(
                    "Both award roles must exist below TanOS's highest role and be assignable."
                )
        desired = {}
        for role_id, rows in winners.items():
            desired[role_id] = {}
            for row in rows:
                verified = {}
                for discord_id in await self.bloxlink.reverse_lookup(row["uid"]):
                    try:
                        member = await guild.fetch_member(discord_id)
                    except discord.NotFound:
                        continue
                    if member.bot:
                        continue
                    try:
                        selected = await self.bloxlink.lookup(discord_id)
                    except PermissionError:
                        continue
                    if selected == row["uid"]:
                        verified[discord_id] = member
                if len(verified) != 1:
                    raise AwardRoleError(
                        f"Cannot uniquely verify {row['username']}'s Discord account in this server. No award roles were changed."
                    )
                row["discord_id"] = next(iter(verified))
                desired[role_id].update(verified)
        # Fetch the full membership list so former holders are removed even after a restart.
        holders = {role_id: {} for role_id in AWARD_TITLES}
        async for member in guild.fetch_members(limit=None):
            member_roles = {role.id for role in member.roles}
            for role_id, members in holders.items():
                if role_id in member_roles:
                    members[member.id] = member
        return roles, desired, holders

    async def apply(self, plan):
        roles, desired, holders = plan
        reason = "Weekly award replacement by /quota-post"
        # Only touch the two configured award roles; repeated runs reconcile the same state.
        for role_id in AWARD_TITLES:
            for uid, member in holders[role_id].items():
                if uid not in desired[role_id]:
                    await member.remove_roles(roles[role_id], reason=reason, atomic=True)
            for uid, member in desired[role_id].items():
                if uid not in holders[role_id]:
                    await member.add_roles(roles[role_id], reason=reason, atomic=True)
