"""Strict extraction of punishment metadata from the configured, trusted Dyno logs."""

import re

KINDS = {
    "member warned": "warning",
    "member banned": "ban",
    "member muted": "mute",
    "member timed out": "timeout",
    "member timeout": "timeout",
    "warn": "warning",
    "warning": "warning",
    "ban": "ban",
    "mute": "mute",
    "timeout": "timeout",
    "warned": "warning",
    "banned": "ban",
    "muted": "mute",
    "timed out": "timeout",
}


def dyno_records(message, config):
    if message.channel.id != config["dyno_log_channel_id"]:
        return []
    if message.webhook_id:
        trusted = message.webhook_id in config["dyno_webhook_ids"]
    else:
        trusted = message.author.bot and message.author.id in config["dyno_bot_ids"]
    if not trusted:
        return []
    result = {}
    for index, embed in enumerate(message.embeds):
        data = embed.to_dict()
        label = (data.get("title") or data.get("author", {}).get("name") or "").strip()
        description = (data.get("description") or "").replace("**", "").strip()
        kind = (
            KINDS.get(label.casefold())
            if data.get("title") or label.casefold().startswith("member ")
            else None
        )
        # Case logs can carry their action in a dedicated field or in the title.
        for field in data.get("fields", []):
            if field["name"].strip().casefold() in {"action", "type"}:
                kind = KINDS.get(field["value"].strip().casefold(), kind)
        if kind is None and (data.get("title") or re.match(r"^case\s*#?\d+", label, re.IGNORECASE)):
            action = re.match(
                r"^(?:case\s*#?\d+\s*[|:-]\s*)?(warn(?:ing)?|ban|mute|timeout)\b(?:\s*[|:-]|$)",
                label,
                re.IGNORECASE,
            )
            if action:
                kind = KINDS.get(action[1].casefold())
        if kind is None:
            action = re.match(
                r"^<@!?(\d{15,22})>\s+(?:(?:was|has been)\s+)?(warned|banned|muted|timed out)\b",
                description,
                re.IGNORECASE,
            )
            if action:
                kind = {
                    "warned": "warning",
                    "banned": "ban",
                    "muted": "mute",
                    "timed out": "timeout",
                }[action[2].casefold()]
            elif re.match(
                r"^<@!?\d{15,22}> was given the [`'](?:Muted|Mute)[`'] role",
                description,
                re.IGNORECASE,
            ):
                kind = "mute"
        if kind is None:
            continue
        identifiers = set()
        mention = re.match(r"^<@!?(\d{15,22})>", description)
        if mention:
            identifiers.add(int(mention[1]))
        footer = data.get("footer", {}).get("text", "")
        target = re.search(r"\b(?:User ID|ID):\s*(\d{15,22})\b", footer, re.IGNORECASE)
        if target:
            identifiers.add(int(target[1]))
        for field in data.get("fields", []):
            if field["name"].strip().casefold() in {
                "user",
                "member",
                "offender",
                "target",
                "user id",
            }:
                ids = re.findall(r"(?<!\d)(\d{15,22})(?!\d)", field["value"])
                identifiers.update(map(int, ids))
        if len(identifiers) != 1:
            continue
        target_id = identifiers.pop()
        if not 0 < target_id < 2**63:
            continue
        case = re.search(r"\bcase\s*#?\s*(\d+)\b", label + " " + footer, re.IGNORECASE)
        key = f"case:{case[1]}:{target_id}" if case else f"message:{message.id}:{index}"
        result[(key, kind)] = {
            "guild_id": message.guild.id,
            "record_key": key,
            "kind": kind,
            "target_id": target_id,
            "source_message_id": message.id,
            "created_at": message.created_at,
        }
    return list(result.values())
