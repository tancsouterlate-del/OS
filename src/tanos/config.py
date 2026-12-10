import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

AREA_ROLES = {
    "main_boa": None,
    "class_x": None,
    "intelligence": 1280627688809299978,
    "security": 1277614086053695560,
    "directive": 1277614211320516639,
    "human_services": 1277614296649564180,
    "research": 1277614370876162139,
    "logistics": 1405366262548402331,
}


def load_areas(path: str) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if set(data["areas"]) != set(AREA_ROLES):
        raise ValueError("Configuration must contain exactly the eight TanOS areas")
    groups = data["channel_groups"]
    assigned = []
    for area in data["areas"].values():
        group = area["channel_group"]
        if group is not None:
            if group not in groups:
                raise ValueError("Unknown channel group")
            assigned.append(group)
    if len(assigned) != len(set(assigned)):
        raise ValueError("A channel group cannot belong to two areas")
    channels = [v for group in groups.values() for v in group.values()]
    if any(type(v) is not int or v <= 0 for v in channels) or len(channels) != len(set(channels)):
        raise ValueError("Channel IDs must be positive and unique")
    if any(set(g) != {"proposals", "discussion", "passed", "failed"} for g in groups.values()):
        raise ValueError("Each group needs proposals, discussion, passed and failed")
    return data


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    guild_id: int
    primary_url: str = field(repr=False)
    ledger_url: str = field(repr=False)
    areas_path: str = "config/areas.json"
    sync_commands: bool = False
    test_single_approval: bool = False
    community_guild_id: int = 0
    community_channel_id: int = 0

    @classmethod
    def from_env(cls, require_token: bool = True):
        load_dotenv()
        token = os.getenv("DISCORD_TOKEN", "").strip()
        if require_token and not token:
            raise ValueError("Set DISCORD_TOKEN in .env")
        guild = int(os.getenv("DISCORD_GUILD_ID", "0"))
        if guild <= 0:
            raise ValueError("Set a positive DISCORD_GUILD_ID")
        urls = [os.getenv(k, "") for k in ("PRIMARY_DATABASE_URL", "LEDGER_DATABASE_URL")]
        for value in urls:
            if make_url(value).drivername != "postgresql+asyncpg":
                raise ValueError("Use postgresql+asyncpg database URLs")
        identities = [(u.host, u.port or 5432, u.database) for u in map(make_url, urls)]
        if identities[0] == identities[1]:
            raise ValueError("Primary and ledger must be separate databases")
        return cls(
            token,
            guild,
            *urls,
            os.getenv("AREAS_CONFIG", "config/areas.json"),
            os.getenv("SYNC_COMMANDS", "false").lower() == "true",
            os.getenv("TEST_SINGLE_APPROVAL", "false").lower() == "true",
            int(os.getenv("COMMUNITY_GUILD_ID", "0")),
            int(os.getenv("COMMUNITY_CHANNEL_ID", "0")),
        )
