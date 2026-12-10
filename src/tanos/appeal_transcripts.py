"""Self-contained ticket transcripts; export failures must block ticket deletion."""

import asyncio
import html
import io
import json
import re
import zipfile

import discord


def zip_bytes(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return output.getvalue()


def archives_for(row, channel_name, records, assets, maximum):
    data = json.dumps(
        {
            "appeal_id": str(row.id),
            "kind": row.kind,
            "decision": row.state,
            "reviewer_id": row.reviewer_id,
            "decision_reason": row.decision_reason,
            "channel": channel_name,
            "messages": records,
        },
        ensure_ascii=False,
        indent=2,
    )
    chat = []
    for record in records:
        content = html.escape(record["content"])
        for embed in record["embeds"]:
            content += (
                "\n"
                + html.escape(str(embed.get("title", "")))
                + "\n"
                + html.escape(str(embed.get("description", "")))
            )
            for field in embed.get("fields", []):
                content += (
                    "\n"
                    + html.escape(str(field.get("name", "")))
                    + ": "
                    + html.escape(str(field.get("value", "")))
                )
        links = " ".join(
            f'<a href="{html.escape(item["file"], quote=True)}">{html.escape(item["filename"])}</a>'
            for item in record["attachments"]
        )
        chat.append(
            "<article><strong>"
            + html.escape(record["display_name"])
            + "</strong> <small>"
            + html.escape(record["created_at"])
            + "</small><pre>"
            + content
            + "</pre>"
            + links
            + "</article>"
        )
    document = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Appeal transcript</title>"
        "<style>body{background:#202225;color:#eee;font:15px system-ui;margin:32px}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere}article{background:#2b2d31;padding:16px;margin:12px 0;border-radius:8px}small{color:#aaa}a{color:#76b8ff}</style></head><body>"
        "<h1>Appeal ticket transcript</h1><p>Extract all ZIP parts into one folder. "
        "Attachment copies are in assets/.</p>" + "".join(chat) + "</body></html>"
    )
    base = [("transcript.html", document.encode()), ("transcript.json", data.encode())]
    if len(zip_bytes(base)) > maximum:
        raise ValueError("Transcript text exceeds the log upload limit; ticket retained.")
    groups, current = [], []
    for asset in assets:
        if len(zip_bytes(base + current + [asset])) > maximum:
            if current:
                groups.append(current)
                current = []
            if len(zip_bytes(base + [asset])) > maximum:
                raise ValueError(
                    "A ticket attachment exceeds the log upload limit; ticket retained."
                )
        current.append(asset)
    if current or not groups:
        groups.append(current)
    return [
        (f"appeal-{row.id}-part-{i:03d}.zip", zip_bytes(base + group))
        for i, group in enumerate(groups, 1)
    ]


async def capture_ticket(channel, row, maximum):
    newest = [message async for message in channel.history(limit=1)]
    cutoff = newest[0].id if newest else 0
    records, assets, total = [], [], 0
    async for message in channel.history(
        limit=None, oldest_first=True, before=discord.Object(id=cutoff + 1)
    ):
        if len(records) >= 10000:
            raise ValueError("Ticket exceeds the transcript message limit; ticket retained.")
        attachments = []
        for attachment in message.attachments:
            total += attachment.size
            if total > 64 * 1024 * 1024:
                raise ValueError("Ticket attachments exceed the export budget; ticket retained.")
            filename = re.sub(r"[^A-Za-z0-9_.-]", "_", attachment.filename)[:96]
            path = f"assets/{message.id}-{attachment.id}-{filename}"
            body = await asyncio.wait_for(attachment.read(), timeout=30)
            assets.append((path, body))
            attachments.append({"filename": attachment.filename, "file": path, "size": len(body)})
        records.append(
            {
                "id": str(message.id),
                "author_id": str(message.author.id),
                "username": str(message.author),
                "display_name": message.author.display_name,
                "created_at": message.created_at.isoformat(),
                "edited_at": message.edited_at.isoformat() if message.edited_at else None,
                "content": message.content,
                "embeds": [embed.to_dict() for embed in message.embeds],
                "attachments": attachments,
                "reply_to": str(message.reference.message_id) if message.reference else None,
            }
        )
    if cutoff and (not records or int(records[-1]["id"]) != cutoff):
        raise ValueError("Ticket history could not be fully verified; ticket retained.")
    return cutoff, archives_for(row, channel.name, records, assets, maximum)
