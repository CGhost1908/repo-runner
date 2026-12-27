"""Fix #355: `${VAR:?msg}` cozulur ve compose uygulama servisinin yan servis ana makineli baglanti ortami yerel uygulamaya gider.

Belirti (healthysync d90aca7.log): `RuntimeError: DATABASE_URL is required.` Uygulama yalniz os.environ okur; compose `api`
servisi `DATABASE_URL: ...:${POSTGRES_PASSWORD:?...}@db:5432/...` verir. `:?` bicimi cozulmedigi icin hem db parolasi hem URL
dusuyordu, yerel uygulamaya URL hic verilmiyordu. Ag yok, tmp_path; deger repo dosyalarindan (yer tutucu) gelir.
"""
from backend.services import sidecars

COMPOSE = """services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: ${POSTGRES_USER:-appuser}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in .env}
    ports:
      - "5432:5432"
  api:
    build: .
    environment:
      DATABASE_URL: postgresql+psycopg://${POSTGRES_USER:-appuser}:${POSTGRES_PASSWORD:?Set it}@db:5432/app
      API_TOKEN: ${API_TOKEN:?Set API_TOKEN in .env}
"""
DB = {"name": "db"}


def _repo(tmp_path, env_example="POSTGRES_PASSWORD=placeholder-pw\nAPI_TOKEN=placeholder-token\n"):
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    if env_example is not None:
        (tmp_path / ".env.example").write_text(env_example, encoding="utf-8")
    return tmp_path


def test_required_form_resolves_from_repo_env_files():
    assert sidecars.resolve_vars("${A:?m}-${B?m}", {"A": "1", "B": "2"}) == "1-2"
    assert sidecars.resolve_vars("${A:-d}", {}) == "d" and sidecars.resolve_vars("${A}", {"A": "x"}) == "x"
    assert sidecars.resolve_vars("${A:?m}", {}) is None  # not set in the repo: still unresolved, never invented


def test_db_sidecar_gets_the_required_password(tmp_path):
    svc = sidecars.infra_services(_repo(tmp_path))[0]
    assert "POSTGRES_PASSWORD=placeholder-pw" in svc["env"]


def test_native_app_gets_database_url_with_loopback_host(tmp_path):
    repo = _repo(tmp_path)
    env = sidecars.compose_app_host_env(repo, [DB], [repo / ".env"])
    assert env == {"DATABASE_URL": "postgresql+psycopg://appuser:placeholder-pw@127.0.0.1:5432/app"}  # API_TOKEN: no sidecar host


def test_app_defined_keys_and_missing_values_are_left_alone(tmp_path):
    repo = _repo(tmp_path, env_example="POSTGRES_PASSWORD=pw\nDATABASE_URL=postgres://x@db/y\n")
    assert sidecars.compose_app_host_env(repo, [DB], [repo / ".env.example"]) == {}
    bare = _repo(tmp_path / "bare", env_example=None) if (tmp_path / "bare").mkdir() is None else None
    assert sidecars.compose_app_host_env(bare, [DB], []) == {}  # no password anywhere: nothing invented


def test_no_compose_or_no_sidecar_changes_nothing(tmp_path):
    """workbuddy-manager (server/main.py) and codex-lb (app/main.py) shapes: no compose app env -> same as before."""
    for rel in ("server/main.py", "app/main.py"):
        root = tmp_path / rel.split("/")[0]
        root.mkdir()
        (root / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
        assert sidecars.compose_app_host_env(tmp_path, [DB], []) == {}
        assert sidecars.compose_app_host_env(tmp_path, [], []) == {}
    repo = _repo(tmp_path / "x") if (tmp_path / "x").mkdir() is None else None
    assert sidecars.compose_app_host_env(repo, [], []) == {}
