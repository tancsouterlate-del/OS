"""Upload only deployment files; never upload secrets, backups or tools."""

import shutil
import subprocess
from pathlib import Path


def main():
    staging = Path(".railway-upload")
    staging.mkdir(exist_ok=True)
    for name in (
        "Dockerfile",
        ".dockerignore",
        "railway.json",
        "pyproject.toml",
        "requirements-runtime.lock",
        "alembic.ini",
    ):
        shutil.copy2(name, staging / name)
    for name in ("src", "config", "assets", "migrations", "deploy"):
        shutil.copytree(
            name,
            staging / name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    subprocess.run(
        [
            str(Path(".tools/railway.exe")),
            "up",
            str(staging),
            "--path-as-root",
            "--service",
            "TanOS",
            "--detach",
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
