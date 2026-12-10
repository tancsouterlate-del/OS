"""Calendar labels for the manually closed quota week."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def week_label(started):
    local = datetime.fromisoformat(started).astimezone(ZoneInfo("America/Chicago")).date()
    monday = local - timedelta(days=local.weekday())
    sunday = monday + timedelta(days=6)
    if monday.year != sunday.year:
        dates = f"{monday:%B} {monday.day}, {monday.year}–{sunday:%B} {sunday.day}, {sunday.year}"
    elif monday.month != sunday.month:
        dates = f"{monday:%B} {monday.day}–{sunday:%B} {sunday.day}, {sunday.year}"
    else:
        dates = f"{monday:%B} {monday.day}–{sunday.day}, {sunday.year}"
    return f"Week of {dates}"
