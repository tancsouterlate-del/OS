"""Explainable screening heuristic; scores are not calibrated probabilities."""

from datetime import UTC, datetime

import discord


def age_days(value, now):
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        days = (now - stamp).total_seconds() / 86400
        return days if days >= 0 else None
    except (AttributeError, TypeError, ValueError):
        return None


def age_points(days, maximum):
    if days < 7:
        return maximum
    if days < 30:
        return round(maximum * 0.75)
    if days < 90:
        return round(maximum * 0.375)
    if days < 180:
        return round(maximum * 0.125)
    return 0


def assess_alt(member, outline, message_count, history_complete, now=None):
    """Fixed-budget evidence score. Missing observations never add points."""
    now = now or datetime.now(UTC)
    signals, missing, domains, positive = [], [], set(), set()
    score = 0

    def add(domain, text, points):
        nonlocal score
        domains.add(domain)
        score += points
        if points > 0:
            positive.add(domain)
        signals.append(f"{text} ({points:+d})")

    profile = outline.get("profile") or {}
    ra = age_days(profile.get("created"), now)
    da = age_days(getattr(member, "created_at", None), now)
    for name, days, weight in (("Roblox", ra, 12), ("Discord", da, 8)):
        if days is None:
            missing.append(f"{name} account age")
        else:
            add("age", f"{name} account: {int(days):,} days", age_points(days, weight))
    if ra is not None and da is not None:
        aligned = max(ra, da) < 90 and abs(ra - da) <= 7
        add(
            "age",
            "Recent account creation dates aligned" if aligned else "Account creation dates",
            10 if aligned else 0,
        )

    friends, followers, following = (outline.get(k) for k in ("friends", "followers", "following"))
    valid = lambda n: type(n) is int and n >= 0
    if valid(friends) and valid(followers):
        points = (
            12 if friends <= 5 and followers <= 2 else 6 if friends <= 15 and followers <= 5 else 0
        )
        if valid(following) and following == 0 and points:
            points += 3
        add(
            "social",
            f"Connections: {friends} friends, {followers} followers, {following if valid(following) else 'unknown'} following",
            points,
        )
    else:
        missing.append("Social connections")

    tenure = age_days(getattr(member, "joined_at", None), now)
    if tenure is not None and tenure >= 7 and history_complete and valid(message_count):
        # Long-standing inactive accounts remain assessable regardless of age.
        rate = message_count / tenure
        if message_count <= 1 and tenure >= 90:
            points = 35
        elif message_count < 5 and tenure >= 30:
            points = 28
        elif rate < 0.1 and tenure >= 30:
            points = 20
        elif message_count < 5:
            points = 12
        elif rate < 0.5 and tenure >= 30:
            points = 8
        else:
            points = 0
        add(
            "activity",
            f"Server activity: {message_count:,} recorded messages over {int(tenure):,} days",
            points,
        )
    else:
        missing.append("Reliable server activity")

    groups = outline.get("groups") or {}
    count, base = groups.get("count"), groups.get("base_percent")
    if valid(count):
        add("groups", f"Groups: {count}", 10 if count <= 2 else 5 if count <= 5 else 0)
    else:
        missing.append("Group count")
    if valid(count) and count >= 5 and type(base) in (int, float) and 0 <= base <= 100:
        add(
            "groups",
            f"Base-rank memberships: {base:.0f}%",
            10 if base >= 90 else 6 if base >= 75 else 0,
        )
    elif valid(count) and count < 5:
        signals.append("Base-rank percentage: sample too small (+0)")
    else:
        missing.append("Base-rank percentage")

    rap = outline.get("collectible_rap")
    if valid(rap):
        add("investment", f"Visible collectible RAP: {rap:,} Robux", -5 if rap >= 1000 else 0)
    else:
        missing.append("Visible collectible RAP")
    badges = outline.get("badges")
    if isinstance(badges, str) and badges.isdigit():
        add("experience", f"Public badges: {int(badges):,}", -5 if int(badges) >= 100 else 0)
    else:
        missing.append("Public badge count")
    score = max(0, min(100, score))
    # A single weak indicator or missing evidence cannot support a reassuring
    # 'Low' label. Coverage describes data availability, not statistical confidence.
    enough = len(domains) >= 4 and ra is not None and da is not None
    level = (
        "Inconclusive"
        if not enough
        else "Elevated"
        if score >= 60 and len(positive) >= 2
        else "Moderate"
        if score >= 25
        else "Low observed signals"
    )
    return {
        "score": score,
        "level": level,
        "signals": signals,
        "missing": missing,
        "coverage": len(domains),
    }


def alt_risk_card(member, outline, message_count, history_complete, now=None):
    result = assess_alt(member, outline, message_count, history_complete, now)
    level = result["level"]
    colour = (
        0x95A5A6
        if level == "Inconclusive"
        else 0xE67E22
        if level == "Elevated"
        else 0xF1C40F
        if level == "Moderate"
        else 0x2ECC71
    )
    card = discord.Embed(title="Alt Account Assessment", colour=colour)
    card.add_field(
        name="Evidence score", value=f"**{result['score']}/100 - {level}**", inline=False
    )
    # Split without exceeding Discord's 1,024-character field limit.
    chunks = [""]
    for line in result["signals"]:
        if len(chunks[-1]) + len(line) + 1 > 1000:
            chunks.append("")
        chunks[-1] += line + "\n"
    for index, chunk in enumerate(chunks):
        if chunk:
            card.add_field(
                name="Signals" if index == 0 else "Signals (continued)",
                value=chunk.strip(),
                inline=False,
            )
    if result["missing"]:
        card.add_field(
            name="Unavailable evidence", value=", ".join(result["missing"]), inline=False
        )
    card.add_field(
        name="Meaning",
        value="Evidence score, not a probability or proof of an alt. Account age and spending cannot establish ownership. Quiet genuine members can score highly; established alts can have few observable signals.",
        inline=False,
    )
    return card
