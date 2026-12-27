"""Fix #868: yerel MIGRATION_DATABASE_URL farkli bir kullanici bildiriyorsa postgres yan servisi o sahip rolle kurulur (shipkeepdev/shipkeep)."""
from pathlib import Path

from backend.services import env_loopback_sidecar as el

SHIPKEEP = '''MIGRATION_DATABASE_URL=postgresql://owner_role:owner-pw@localhost:5432/appdb
DATABASE_URL=postgresql://app_role:app-pw@localhost:5432/appdb
'''


def _pg(tmp_path: Path, text: str) -> dict:
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    return {e["name"]: e for e in el.services(tmp_path, [])}["postgres"]


def test_separate_local_migration_user_owns_the_database(tmp_path):
    pg = _pg(tmp_path, SHIPKEEP)
    assert "POSTGRES_USER=owner_role" in pg["env"] and "POSTGRES_PASSWORD=owner-pw" in pg["env"]
    assert "POSTGRES_DB=appdb" in pg["env"] and pg["port_pairs"] == [(5432, 5432)]
    assert not any("app_role" in e or "app-pw" in e for e in pg["env"])


def test_same_user_or_missing_migration_url_changes_nothing(tmp_path):
    same = _pg(tmp_path, "MIGRATION_DATABASE_URL=postgresql://app_role:other@localhost/appdb\nDATABASE_URL=postgresql://app_role:app-pw@localhost/appdb\n")
    assert "POSTGRES_USER=app_role" in same["env"] and "POSTGRES_PASSWORD=app-pw" in same["env"]
    only = _pg(tmp_path, "DATABASE_URL=postgresql://app_role:app-pw@localhost/appdb\n")
    assert "POSTGRES_USER=app_role" in only["env"] and "POSTGRES_PASSWORD=app-pw" in only["env"]


def test_remote_or_non_postgres_migration_url_is_ignored(tmp_path):
    remote = _pg(tmp_path, "MIGRATION_DATABASE_URL=postgresql://owner_role:x@db.example.com/appdb\nDATABASE_URL=postgresql://app_role:app-pw@localhost/appdb\n")
    assert "POSTGRES_USER=app_role" in remote["env"]
    other = _pg(tmp_path, "MIGRATION_DATABASE_URL=mysql://owner_role:x@localhost/appdb\nDATABASE_URL=postgresql://app_role:app-pw@localhost/appdb\n")
    assert "POSTGRES_USER=app_role" in other["env"]


def test_owner_without_password_uses_local_trust(tmp_path):
    pg = _pg(tmp_path, "MIGRATION_DATABASE_URL=postgresql://owner_role@localhost/appdb\nDATABASE_URL=postgresql://app_role:app-pw@localhost/appdb\n")
    assert "POSTGRES_USER=owner_role" in pg["env"] and pg["env"][-1] == "POSTGRES_HOST_AUTH_METHOD=trust"
