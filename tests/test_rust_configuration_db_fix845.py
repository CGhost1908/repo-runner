"""Fix #845: `configuration/base.yaml` icindeki turu yazilmamis yerel veritabani yan servis olarak acilir (qarax/qarax)."""
import pytest

from backend.services import config_loopback_sidecar as rule

BASE = """application:
  port: 8000
database:
  host: "127.0.0.1"
  port: 5432
  username: "qarax"
  password: "qarax"
  database_name: "qarax"
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "configuration").mkdir()
    (tmp_path / "configuration" / "base.yaml").write_text(BASE, encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text('[workspace]\nmembers = ["api"]\n', encoding="utf-8")
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "Cargo.toml").write_text('sqlx = { version = "0.8", features = ["postgres"] }', encoding="utf-8")
    return tmp_path


def test_untyped_database_section_starts_postgres(repo):
    [entry] = rule.services(repo, [])
    assert entry["name"] == "postgres" and entry["ports"] == [5432]
    assert entry["env"] == ["POSTGRES_USER=qarax", "POSTGRES_PASSWORD=qarax", "POSTGRES_DB=qarax"]


@pytest.mark.parametrize("old, new", [("127.0.0.1", "db.example.com"), ("5432", "6000"), ("database:", "cache:")])
def test_other_sections_start_nothing(repo, old, new):
    (repo / "configuration" / "base.yaml").write_text(BASE.replace(old, new), encoding="utf-8")
    assert rule.services(repo, []) == []


def test_without_a_client_library_nothing_starts(repo):
    (repo / "api" / "Cargo.toml").write_text("serde = \"1\"", encoding="utf-8")
    assert rule.services(repo, []) == []
