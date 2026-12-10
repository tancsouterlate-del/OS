import re
from urllib.parse import urlsplit

from tanos.config import AREA_ROLES
from tanos.policy import ADMINISTRATOR, OVERWATCH, is_class_x, permissions


def department_choices(roles: set[int]) -> list[str]:
    """Return every proposal area this member may choose in /propose."""
    if ADMINISTRATOR in roles:
        return [area for area, role in AREA_ROLES.items() if role is not None] + ["class_x"]
    departments = [
        area
        for area, role in AREA_ROLES.items()
        if role is not None and role in roles and permissions(area, roles, role).propose
    ]
    if departments:
        return departments
    if OVERWATCH in roles:
        return ["class_x"]
    return []


def proposal_choices(roles: set[int]) -> list[str]:
    """Add Class-X as an explicit alternate when a member can also choose a department."""
    choices = department_choices(roles)
    if choices and is_class_x(roles) and "class_x" not in choices:
        choices.append("class_x")
    return choices


def normalize_type(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{0,31}", value):
        raise ValueError(
            "Type must be 1–32 characters: letters, numbers, spaces or hyphens; start with a letter"
        )
    normalized = re.sub(r"[ -]+", "-", value).strip("-").lower()
    if not normalized:
        raise ValueError("Enter a proposal type")
    return normalized


def attachment_links(value: str) -> list[str]:
    if len(value) > 1000:
        raise ValueError("Attachment links must total at most 1,000 characters")
    links = [line.strip() for line in value.splitlines() if line.strip()]
    if len(links) > 5:
        raise ValueError("Use at most five attachment links, one per line")
    for link in links:
        parsed = urlsplit(link)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or any(character.isspace() or ord(character) < 32 for character in link)
        ):
            raise ValueError(
                "Use complete HTTPS attachment links without credentials, one per line"
            )
    return list(dict.fromkeys(links))
