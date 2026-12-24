"""Fix #336: a Postgres sidecar follows the login in appsettings.json ConnectionStrings (Npgsql form), offline."""
import json
from pathlib import Path

from backend.services import sidecars

COMPOSE = """services:
  db:
    image: postgres:18-alpine
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
"""


def _repo(tmp: Path, conn: str) -> Path:
    (tmp / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (tmp / ".env.example").write_text("POSTGRES_PASSWORD=composepw\n", encoding="utf-8")
    web = tmp / "src" / "Web"
    web.mkdir(parents=True)
    (web / "appsettings.json").write_text(json.dumps({"ConnectionStrings": {"Main": conn}}), encoding="utf-8")
    return tmp


def _env(repo: Path) -> dict[str, str]:
    env = next(s["env"] for s in sidecars.infra_services(repo) if s["name"] == "db")
    return dict(e.split("=", 1) for e in env if "=" in e)


def test_npgsql_connection_string_login_is_followed(tmp_path):
    env = _env(_repo(tmp_path, "Host=localhost;Port=5432;Database=appdb;Username=appuser;Password=appsecret;"))
    assert (env["POSTGRES_USER"], env["POSTGRES_PASSWORD"], env["POSTGRES_DB"]) == ("appuser", "appsecret", "appdb")


def test_remote_host_is_not_followed(tmp_path):
    env = _env(_repo(tmp_path, "Host=db.example.com;Port=5432;Database=x;Username=u;Password=remotepw;"))
    assert env.get("POSTGRES_PASSWORD") != "remotepw" and env.get("POSTGRES_USER") != "u"


def test_other_port_is_not_followed(tmp_path):
    env = _env(_repo(tmp_path, "Host=localhost;Port=6000;Database=x;Username=u;Password=otherpw;"))
    assert env.get("POSTGRES_PASSWORD") != "otherpw"
