"""Private, paginated quota report cards for authorized officers."""

import discord

from quota.store import points
from tanos.quota_post_ui import needs_events, rank_number


def quota_report_pages(people, snapshot, exempt, week):
    people = {uid: person for uid, person in people.items() if rank_number(person) < 11}
    below, met, exempt_count = [], 0, 0
    for uid, person in sorted(people.items(), key=lambda item: item[1]["username"].casefold()):
        if person["username"].casefold() in exempt:
            exempt_count += 1
            continue
        activity = snapshot.get(uid)
        seconds = activity.weekly if activity else 0
        event_points = points(activity) / 2 if activity else 0
        nco = needs_events(person)
        if seconds >= 1800 and (not nco or event_points >= 1):
            met += 1
            continue
        minutes = seconds / 60
        details = f"**Time:** {minutes:g} / 30 minutes"
        details += f" · {max(0, 30 - minutes):g} remaining" if seconds < 1800 else " · Met"
        details += f"\n**Event:** {event_points:g}/1"
        if nco:
            details += (
                f" · {max(0, 1 - event_points):g} remaining" if event_points < 1 else " · Met"
            )
        else:
            details += " · Not required for this rank"
        details += f"\n[Roblox profile](https://www.roblox.com/users/{uid}/profile)"
        below.append((f"{person['username']} · {person['rank']}", details))
    chunks = [below[index : index + 8] for index in range(0, len(below), 8)] or [[]]
    pages = []
    for index, chunk in enumerate(chunks):
        embed = discord.Embed(
            title="Weekly Quota Report",
            description=f"**{week}**\nMonday–Sunday · Chicago time",
            colour=0xF08080 if below else 0x57F287,
        )
        embed.set_author(name="Security Corps", icon_url="attachment://security.png")
        embed.add_field(
            name="Summary",
            value=f"**{len(below)}** below quota · **{met}** met quota · **{exempt_count}** exempt\n**{len(people)}** current members",
            inline=False,
        )
        if not chunk:
            embed.add_field(
                name="All quotas met",
                value="Everyone who is not exempt meets the weekly requirements.",
                inline=False,
            )
        for name, details in chunk:
            embed.add_field(name=name[:256], value=details, inline=False)
        embed.set_footer(
            text=f"Page {index + 1} of {len(chunks)} · Required: 30 minutes; NCOs and above also need 1 event point"
        )
        pages.append(embed)
    return pages


class QuotaReportView(discord.ui.View):
    def __init__(self, cog, owner_id, pages):
        super().__init__(timeout=600)
        self.cog, self.owner_id, self.pages, self.page = cog, owner_id, pages, 0
        self.update_buttons()

    def update_buttons(self):
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page == len(self.pages) - 1

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id or not await self.cog.authorized(interaction):
            await interaction.response.send_message(
                "Only the officer who requested this report can use it.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction, button):
        self.page = max(0, self.page - 1)
        self.update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.page], view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary)
    async def next(self, interaction, button):
        self.page = min(len(self.pages) - 1, self.page + 1)
        self.update_buttons()
        await interaction.response.edit_message(embed=self.pages[self.page], view=self)
