from datetime import UTC
from pathlib import Path

import discord

AREA_NAMES = {
    "main_boa": "Main BoA",
    "class_x": "Class-X",
    "intelligence": "Intelligence Operations Bureau",
    "security": "Security Corps",
    "directive": "The Directive",
    "human_services": "Monarch Human Services",
    "research": "Research Institute",
    "logistics": "Logistics and Engineering Services",
}

# Source checkouts keep assets beside src; deployed wheels use the app working directory.
LOGO_DIRECTORY = Path(__file__).resolve().parents[2] / "assets" / "logos"
if not LOGO_DIRECTORY.is_dir():
    LOGO_DIRECTORY = Path.cwd() / "assets" / "logos"
YES_EMOJI = "<:yes:1558582282279846039>"
NO_EMOJI = "<:no:1558582302118903888>"
DEPARTMENT_COLOURS = {
    "security": 0xF08080,
    "research": 0x3498DB,
    "intelligence": 0x95A5A6,
    "logistics": 0xF1C40F,
    "human_services": 0x2ECC71,
    "directive": 0xE55324,
    "class_x": 0xF08080,
    "main_boa": 0x95A5A6,
}


def proposal_logo_files(branding, area):
    names = [
        branding.get("corporation_logo_file"),
        branding.get("department_logo_files", {}).get(area),
    ]
    files = []
    try:
        for name in dict.fromkeys(names):
            if name:
                path = (LOGO_DIRECTORY / name).resolve()
                if path.parent != LOGO_DIRECTORY.resolve() or path.suffix.lower() not in {
                    ".png",
                    ".webp",
                }:
                    raise ValueError("Logo must be a PNG or WebP in assets/logos")
                files.append(discord.File(path, filename=path.name))
        return files
    except Exception:
        for file in files:
            file.close()
        raise


def proposal_embed(proposal, branding, *, approve_count=0, reject_count=0, published=False):
    """Proposal-channel presentation; results belong in the storage version."""
    origin = getattr(proposal, "origin_area", None) or proposal.area
    embed = discord.Embed(
        title=proposal.title,
        description=proposal.body,
        colour=DEPARTMENT_COLOURS.get(origin, 0x95A5A6) if published else 0x57F287,
    )
    type_label = (
        "RANK PROPOSAL" if proposal.proposal_type == "rank" else proposal.proposal_type.upper()
    )
    header = f"{type_label}-{proposal.motion_number:04d}"
    logo_file = branding.get("corporation_logo_file")
    logo = (
        f"attachment://{Path(logo_file).name}"
        if logo_file
        else branding.get("corporation_logo_url")
    )
    if logo:
        embed.set_author(name=header, icon_url=logo)
    else:
        embed.set_author(name=header)
    embed.add_field(
        name="VOTE COUNT",
        value=(
            f"{approve_count} ✓ | {reject_count} ✗"
            if published
            else f"{YES_EMOJI} {approve_count} Approve | {NO_EMOJI} {reject_count} Reject"
        ),
        inline=False,
    )
    embed.add_field(name="AUTHOR", value=f"<@{proposal.author_id}>", inline=False)
    if proposal.attachment_links:
        embed.add_field(
            name="ATTACHMENTS", value="\n".join(proposal.attachment_links), inline=False
        )
    created = proposal.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    date = created.astimezone(UTC).strftime("%m/%d/%Y %I:%M %p UTC")
    footer = f"{AREA_NAMES[origin]} • Monarch Corporation • {date}"
    department_file = branding.get("department_logo_files", {}).get(origin)
    department_logo = (
        f"attachment://{Path(department_file).name}"
        if department_file
        else branding.get("department_logo_urls", {}).get(origin)
    )
    if department_logo:
        embed.set_footer(text=footer, icon_url=department_logo)
    else:
        embed.set_footer(text=footer)
    return embed


def stored_proposal_embed(proposal, branding, *, approve_count, reject_count):
    """Render a final result for future storage routing; does not send a message."""
    results = {
        "passed": f"{YES_EMOJI} PASSED",
        "failed": f"{NO_EMOJI} FAILED",
        "vetoed": f"{NO_EMOJI} VETOED",
    }
    if proposal.status not in results:
        raise ValueError("Only finalized proposals can have a stored result")
    embed = proposal_embed(
        proposal, branding, approve_count=approve_count, reject_count=reject_count
    )
    embed.add_field(name="RESULT", value=results[proposal.status], inline=False)
    if proposal.status in {"failed", "vetoed"}:
        embed.colour = discord.Colour(0xED4245)
    return embed
