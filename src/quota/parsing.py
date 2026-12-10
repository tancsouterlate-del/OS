"""Strict event templates and webhook durations. No Google/Discord dependencies."""

import re
from decimal import ROUND_HALF_UP, Decimal


def fields(text):
    # Discord bold labels/headings are permitted; values can continue on later lines.
    clean = text.replace("**", "").replace("__", "")
    labels = list(re.finditer(r"(?im)^\s*(?:#+\s*)?([\w -]+):\s*", clean))
    result = {}
    for i, match in enumerate(labels):
        key = match[1].strip().lower()
        end = labels[i + 1].start() if i + 1 < len(labels) else len(clean)
        if key in result:
            raise ValueError(f"Duplicate field: {key}")
        result[key] = clean[match.end() : end].strip()
    return result


def event(text, has_image):
    clean = text.replace("**", "").replace("__", "")
    hosts = re.findall(
        r"(?im)^\s*(?:#+\s*)?(?:name of host|host):[ \t]*`?([A-Za-z0-9_]{3,20})`?[ \t]*$",
        clean,
    )
    labels = re.findall(r"(?im)^\s*(?:#+\s*)?(?:name of host|host):", clean)
    if len(hosts) != 1 or len(labels) != 1:
        raise ValueError("Include exactly one Host: RobloxUsername line")
    host = hosts[0]
    attempted = bool(
        re.search(
            r"(?im)^\s*(?:#+\s*)?(?:(?:event )?attempted[ \t]*:|attempted(?: hosted event)?[ \t]*$)",
            clean,
        )
    )
    if attempted:
        return {"username": host, "category": "attempts", "points_half": 1}
    kinds = re.findall(
        r"(?im)^[ \t]*(?:#+[ \t]*)?(?:event type|type|event):[ \t]*([^\r\n]*)$", clean
    )
    if len(kinds) != 1:
        raise ValueError("Include exactly one Type: On site, Training, or Orientation line")
    kind = kinds[0].strip().strip("`").lower()
    if re.match(r"on[ -]+site\b", kind):
        category = "onsite"
    elif kind == "training":
        category = "trainings"
    elif kind == "orientation":
        category = "orientation"
    else:
        raise ValueError("Type must be On site, Training, or Orientation")
    return {
        "username": host,
        "category": "attempts" if attempted else category,
        "points_half": 1 if attempted else 2,
    }


def duration_seconds(value):
    value = value.strip().strip("`").lower()
    value = re.sub(r"\b(hours?|minutes?|seconds?)\(s\)", r"\1s", value)
    units = list(
        re.finditer(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", value)
    )
    if units:
        remainder = re.sub(
            r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", "", value
        )
        if remainder.strip(" ,"):
            raise ValueError("Unrecognized Session Time format")
        total = sum(
            Decimal(m[1]) * (3600 if m[2].startswith("h") else 60 if m[2].startswith("m") else 1)
            for m in units
        )
    elif re.fullmatch(r"\d+:\d{2}:\d{2}", value):
        h, m, s = map(int, value.split(":"))
        if m >= 60 or s >= 60:
            raise ValueError("Invalid clock duration")
        total = Decimal(h * 3600 + m * 60 + s)
    elif re.fullmatch(r"\d+(?:\.\d+)?", value):
        total = Decimal(value) * 60  # webhook's bare value means minutes
    else:
        raise ValueError("Unrecognized Session Time format")
    if total < 0 or total > 7 * 86400:
        raise ValueError("Session Time out of range")
    return int(total.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def shift(embeds):
    for embed in embeds:
        if "SESSION END" not in (embed.get("title") or "").upper():
            continue
        data = {}
        for f in embed.get("fields", []):
            key = re.sub(r"[^a-z0-9 ]", "", f["name"].lower()).strip()
            if key in data:
                raise ValueError("Duplicate webhook field")
            data[key] = f["value"]
        if embed.get("description"):
            data.update(fields(embed["description"]))
        seconds = duration_seconds(data.get("session time", ""))
        uid = data.get("roblox user id", data.get("user id", ""))
        profile = data.get("roblox profile", "") + " " + (embed.get("description") or "")
        if not re.fullmatch(r"\d+", str(uid).strip("` ")):
            found = re.search(r"roblox\.com/users/(\d+)", profile + str(uid))
            if not found:
                raise ValueError("Missing numeric Roblox user ID")
            uid = found[1]
        return {
            "user_id": int(str(uid).strip("` ")),
            "seconds": seconds,
            "reported_total": data.get("total time", ""),
        }
    return None
