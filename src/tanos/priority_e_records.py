"""Read-only Class E records from the public Monarch Trello board."""

import re
from datetime import datetime

import discord

from tanos.background_profile import public_json

BOARD = "https://trello.com/b/I2f9H0Pt.json"
STATUSES = {"Approved", "Permanent", "Completed", "Appealed"}


def date_text(value):
    try:
        return datetime.fromisoformat(value).strftime("%B %d, %Y")
    except (ValueError, AttributeError, TypeError):
        return "date unavailable"


def record_lines(board, user_id, username):
    if not isinstance(board, dict) or not all(
        isinstance(board.get(key), list) for key in ("cards", "lists", "actions")
    ):
        return None
    lists = {item["id"]: item["name"] for item in board["lists"]}
    if not STATUSES.issubset(set(lists.values())):
        return None
    lines = []
    for card in board["cards"]:
        status = lists.get(card.get("idList"))
        if status not in STATUSES:
            continue
        # Only the subject header/profile field identifies the person. Reasons,
        # proof links and comments can mention unrelated people.
        header = card.get("name", "").split("|", 1)[0]
        names = re.findall(r"[A-Za-z0-9_]+", header)
        name_match = username and username.casefold() in {n.casefold() for n in names}
        description = card.get("desc", "")
        profile = re.split(r"\*\*Departmental Ranks:", description, maxsplit=1)[0]
        ids = {int(n) for n in re.findall(r"roblox\.com/users/(\d+)(?:/|\b)", profile)}
        # Some existing cards have copied, incorrect profile URLs. A mismatched
        # subject header must not attach another player's record by that URL.
        if not name_match and not (user_id in ids and not names):
            continue
        dates = {}
        for action in board["actions"]:
            data = action.get("data", {})
            if data.get("card", {}).get("id") != card.get("id"):
                continue
            destination = data.get("listAfter", {}).get("name")
            if action.get("type") == "createCard":
                destination = data.get("list", {}).get("name")
            if destination in STATUSES and isinstance(action.get("date"), str):
                dates[destination] = min(dates.get(destination, action["date"]), action["date"])
        start = min((dates[s] for s in ("Approved", "Permanent") if s in dates), default=None)
        short = card.get("shortLink", "")
        if not re.fullmatch(r"[A-Za-z0-9]{8}", short):
            return None
        link = f"[View record](https://trello.com/c/{short})"
        text = f"User received Class: E status on {date_text(start)}"
        if status == "Completed":
            text += f", completed {date_text(dates.get('Completed'))}"
        text += f" ({link})."
        if status == "Appealed" or "Appealed" in dates:
            text += f" Appealed {date_text(dates.get('Appealed'))}."
        lines.append(text)
    return lines


async def priority_e_card(http, user_id, outline):
    card = discord.Embed(title="Class: E Records", colour=0xF1C40F)
    username = (outline.get("profile") or {}).get("name")
    if user_id is None or not username:
        card.description = "Unavailable"
        return card
    board = await public_json(http, BOARD)
    try:
        lines = record_lines(board, user_id, username)
    except (KeyError, TypeError, AttributeError, ValueError):
        lines = None
    if lines is None:
        card.description = "Unavailable"
    elif not lines:
        card.description = "The user's record is clean"
    else:
        text = "\n\n".join(lines)
        card.description = (
            text
            if len(text) <= 4096
            else text[:3950] + "\n[More records](https://trello.com/b/I2f9H0Pt)"
        )
    return card
