import runpy

import pytest


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg"])
def test_railway_url_preserves_credentials_and_connection_options(scheme):
    normalize = runpy.run_path("deploy/start.py")["normalize_database_url"]
    assert normalize(f"{scheme}://user:p%40ss@host:5432/database?ssl=require") == (
        "postgresql+asyncpg://user:p%40ss@host:5432/database?ssl=require"
    )
