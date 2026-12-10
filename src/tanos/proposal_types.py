TYPES = {
    "rank": ("Rank", "Promotions and demotions; typically Class A or O."),
    "motion": ("Motion", "Changes to existing law or actions, including server settings."),
    "law": ("Law", "New legislation or proceedings."),
    "secret": ("Secret", "Restricted to the department, Administrator and Class-X."),
    "private": (
        "Private",
        "Normal process within this Board of Advisors server; no community publication.",
    ),
    "recommendation": (
        "Recommendation",
        "Express interest in a department change without forcing it.",
    ),
}
PREFIXES = {"secret": "[S]", "private": "[P]", "recommendation": "[R]"}


def typed_title(title: str, type_key: str) -> str:
    title = title.strip()
    prefix = PREFIXES.get(type_key)
    if prefix and title.upper().startswith(prefix):
        title = title[len(prefix) :].strip()
    elif any(title.upper().startswith(p) for p in PREFIXES.values()):
        raise ValueError("The title prefix must match the selected type")
    if not title:
        raise ValueError("Enter a proposal title")
    result = f"{prefix} {title}" if prefix else title
    if len(result) > 200:
        raise ValueError("Title must be at most 200 characters including its type prefix")
    return result


def community_publishable(type_key: str) -> bool:
    """Required guard for future publication workflows; no publisher exists yet."""
    return type_key in TYPES and type_key not in {"secret", "private"}
