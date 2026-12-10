"""Migrate both Railway databases before starting the single bot worker."""

import os
import subprocess
import sys


def normalize_database_url(value):
    for prefix in ("postgres://", "postgresql://"):
        if value.startswith(prefix):
            return "postgresql+asyncpg://" + value[len(prefix) :]
    return value


def main():
    for name in ("PRIMARY_DATABASE_URL", "LEDGER_DATABASE_URL"):
        if not os.getenv(name):
            raise RuntimeError(f"Set {name} in Railway Variables")
        os.environ[name] = normalize_database_url(os.environ[name])
    for database in ("primary", "ledger"):
        subprocess.run(
            [sys.executable, "-m", "alembic", "-x", f"database={database}", "upgrade", "head"],
            check=True,
        )
    os.execv(sys.executable, [sys.executable, "-m", "tanos"])


if __name__ == "__main__":
    main()
