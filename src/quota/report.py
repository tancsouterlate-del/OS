from quota.store import points


def shortfalls(people, snapshot, exempt):
    lines = []
    for uid, rp in sorted(people.items(), key=lambda x: x[1]["username"].casefold()):
        if rp["username"].casefold() in exempt:
            continue
        p = snapshot.get(uid)
        seconds = p.weekly if p else 0
        half = points(p) if p else 0
        reasons = []
        if seconds < 1800:
            reasons.append(f"{seconds / 60:g}/30 minutes; missing {(1800 - seconds) / 60:g}")
        if rp["rank"] in ("Senior Guard", "Master Guard") and half < 2:
            reasons.append(f"{half / 2:g}/1 event points; missing {(2 - half) / 2:g}")
        if reasons:
            lines.append(rp["username"] + ": " + "; ".join(reasons))
    return "\n".join(lines) or "Everyone who is not exempt meets the weekly quotas."
