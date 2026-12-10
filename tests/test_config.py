import pytest

from tanos.config import Settings


def test_same_database_rejected(monkeypatch):
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setenv("PRIMARY_DATABASE_URL", "postgresql+asyncpg://a:p@localhost/x")
    monkeypatch.setenv("LEDGER_DATABASE_URL", "postgresql+asyncpg://b:q@localhost:5432/x")
    with pytest.raises(ValueError, match="separate"):
        Settings.from_env(require_token=False)


def test_secrets_not_in_repr():
    settings = Settings("secret-token", 1, "secret-primary", "secret-ledger")
    assert "secret" not in repr(settings)
