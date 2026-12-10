"""Export both local PostgreSQL databases without printing credentials."""

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path


def main():
    destination = Path("backups") / ("railway-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S"))
    destination.mkdir(parents=True)
    for name in ("primary", "ledger"):
        target = destination / f"{name}.dump"
        with target.open("wb") as output:
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    f"{name}-db",
                    "pg_dump",
                    "-U",
                    f"tanos_{name}",
                    "-d",
                    f"tanos_{name}",
                    "--format=custom",
                    "--no-owner",
                    "--no-acl",
                ],
                stdout=output,
                stderr=subprocess.PIPE,
                check=False,
            )
        if result.returncode:
            target.unlink(missing_ok=True)
            raise RuntimeError(
                f"Could not back up {name}; confirm Docker and the database are running"
            )
        print(f"Saved {target.name} ({target.stat().st_size} bytes)")
    blacklist = Path("data/application_blacklist.json")
    if blacklist.exists():
        shutil.copy2(blacklist, destination / blacklist.name)
        print("Saved application blacklist")
    print(f"Backup folder: {destination.resolve()}")


if __name__ == "__main__":
    main()
