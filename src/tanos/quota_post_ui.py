"""Public weekly quota posts, grouped by Security Corps rank."""

import discord

from quota.store import points

QUOTA_NOTIFY_ROLES = (1353832548169683097, 1124109375179591690, 1153602653088129044)

RANKS = {
    "Member": 1,
    "Recruit": 1,
    "Junior Guard": 2,
    "Guard": 3,
    "Experienced Guard": 4,
    "Senior Guard": 5,
    "Master Guard": 6,
    "TFD": 7,
    "Security Supervisor": 8,
    "Captain": 9,
    "Security Major": 10,
    "Commander": 11,
    "Head Commander": 12,
    "General": 13,
    "The Administrator": 254,
    "Corporate Chairman": 255,
}
SECTIONS = ("OFFICER CORPS", "NON-COMMISSIONED OFFICERS", "LOW RANK")


def rank_number(person):
    return person.get("rank_number", RANKS.get(person["rank"], 0))


def needs_events(person):
    return rank_number(person) >= 5


MEMBER_AWARD_ROLE = 1353833041474228305
NCO_AWARD_ROLE = 1353832953322409984
AWARD_TITLES = {
    MEMBER_AWARD_ROLE: "Main Force Member of the Month",
    NCO_AWARD_ROLE: "NCO of the Month",
}


def award_winners(people, snapshot, layouts):
    """Exact integer scores: member time; NCO 70% events / 30% time at quota targets."""
    candidates = {MEMBER_AWARD_ROLE: [], NCO_AWARD_ROLE: []}
    roster = layouts["MF Roster"]["entries"]
    for uid, person in people.items():
        rank = rank_number(person)
        if rank >= 8 or person["username"].casefold() not in roster:
            continue
        activity = snapshot.get(uid)
        seconds = activity.weekly if activity else 0
        half = points(activity) if activity else 0
        role = NCO_AWARD_ROLE if rank >= 5 else MEMBER_AWARD_ROLE
        # 6000 units = the score for 30 minutes plus one completed event.
        score = seconds + 2100 * half if role == NCO_AWARD_ROLE else seconds
        if score > 0:
            candidates[role].append(
                {
                    "uid": uid,
                    "username": person["username"],
                    "seconds": seconds,
                    "half": half,
                    "score": score,
                }
            )
    winners = {}
    for role, rows in candidates.items():
        best = max((row["score"] for row in rows), default=0)
        winners[role] = sorted(
            (row for row in rows if row["score"] == best),
            key=lambda row: row["username"].casefold(),
        )
    return winners


def member_award_lines(people, snapshot, layouts, winners=None):
    winners = award_winners(people, snapshot, layouts) if winners is None else winners
    lines = []
    for role, rows in winners.items():
        lines += ["", f"**{AWARD_TITLES[role]}**"]
        if not rows:
            lines.append("No eligible member has logged activity this week.")
        for row in rows:
            name = (
                f"<@{row['discord_id']}>"
                if row.get("discord_id")
                else discord.utils.escape_markdown(row["username"])
            )
            text = f"- {name} — {row['seconds'] / 60:g} minutes"
            if role == NCO_AWARD_ROLE:
                text += f"; {row['half'] / 2:g} event points"
            lines.append(text)
    return lines


def quota_post_messages(people, snapshot, exempt, week, award_lines=None):
    groups = {name: [] for name in SECTIONS}
    for uid, person in sorted(
        people.items(), key=lambda pair: (-rank_number(pair[1]), pair[1]["username"].casefold())
    ):
        rank = rank_number(person)
        if rank >= 11:
            continue
        section = SECTIONS[0 if rank >= 8 else 1 if rank >= 5 else 2]
        activity = snapshot.get(uid)
        seconds = activity.weekly if activity else 0
        minutes = seconds / 60
        is_exempt = person["username"].casefold() in exempt
        time_status = "*Exempt*" if is_exempt else "Pass" if seconds >= 1800 else "Fail"
        name = discord.utils.escape_markdown(person["username"])
        role = discord.utils.escape_markdown(person["rank"])
        line = f"{name} - {role} | {minutes:g} minutes | {time_status}"
        if needs_events(person):
            completed = (
                activity.orientation + activity.trainings + activity.onsite if activity else 0
            )
            attempted = activity.attempts if activity else 0
            status = (
                "*Exempt*"
                if is_exempt
                else "Pass"
                if activity and points(activity) >= 2
                else "Fail"
            )
            line += f" | {completed} - {attempted} | {status}"
        groups[section].append(line)
    heading = f"# QUOTA CHECK - {week.upper()}"
    legend = (
        "**Format**\nLow rank: Name - Rank | Time | Pass/Fail/*Exempt*\n"
        "NCO and above: Name - Rank | Time | Pass/Fail/*Exempt* | Events - Attempted | Pass/Fail/*Exempt*\n"
        "Required: 30 minutes; NCO and above also need 1 event point. Two attempts = 1 point."
    )
    messages, current = [], heading
    for section, lines in groups.items():
        if not lines:
            lines = ["None."]
        label = f"**[{section}]**"
        for index, line in enumerate(lines):
            addition = (f"\n\n{label}\n\n" if index == 0 else "\n") + line
            if len(current) + len(addition) > 1900:
                messages.append(current)
                current = f"{heading}\n\n{label} (continued)\n\n{line}"
            else:
                current += addition
    if len(current) + len(legend) + 2 > 1900:
        messages.append(current)
        current = heading + "\n\n" + legend
    else:
        current += "\n\n" + legend
    if award_lines:
        for line in ["", *award_lines]:
            addition = "\n" + line
            if len(current) + len(addition) > 1900:
                messages.append(current)
                current = heading + "\n\n" + line
            else:
                current += addition
    role_mentions = " ".join(f"<@&{role_id}>" for role_id in QUOTA_NOTIFY_ROLES)
    if len(current) + len(role_mentions) + 2 > 1900:
        messages.append(current)
        current = role_mentions
    else:
        current += "\n\n" + role_mentions
    messages.append(current)
    return messages
