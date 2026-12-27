"""Fix #292: a natively-run app reaches sidecars on 127.0.0.1, not by compose service name (host process cannot resolve it)."""
import asyncio

from backend.api import routes
from backend.services import sidecars

DB = {"name": "db"}
REDIS = {"name": "redis"}


def _env(tmp_path, text, name=".env"):
    (tmp_path / name).write_text(text, encoding="utf-8")


def test_host_key_and_url_follow_service_names(tmp_path):
    _env(tmp_path, "POSTGRES_HOST=db\nPOSTGRES_PORT=5432\nPOSTGRES_USER=u\nREDIS_URL=redis://redis:6379/0\n"
                   "DATABASE_URL=postgres://u:p@db:5432/app?sslmode=disable\n")
    assert sidecars.native_host_env(tmp_path, [DB, REDIS]) == {
        "POSTGRES_HOST": "127.0.0.1", "REDIS_URL": "redis://127.0.0.1:6379/0",
        "DATABASE_URL": "postgres://u:p@127.0.0.1:5432/app?sslmode=disable"}


def test_other_hosts_and_unrelated_keys_are_untouched(tmp_path):
    _env(tmp_path, "POSTGRES_HOST=localhost\nREDIS_URL=redis://cache.example.com:6379\nDB_HOST=other\nAPP_NAME=db\n")
    assert sidecars.native_host_env(tmp_path, [DB, REDIS]) == {}


def test_no_sidecars_or_no_env_file_changes_nothing(tmp_path):
    assert sidecars.native_host_env(tmp_path, []) == {}
    assert sidecars.native_host_env(tmp_path, [DB]) == {}


def test_template_used_only_when_env_is_missing(tmp_path):
    _env(tmp_path, "POSTGRES_HOST=db\n", ".env.example")
    assert sidecars.native_host_env(tmp_path, [DB]) == {"POSTGRES_HOST": "127.0.0.1"}
    _env(tmp_path, "POSTGRES_HOST=localhost\n")
    assert sidecars.native_host_env(tmp_path, [DB]) == {}


def _run(monkeypatch, tmp_path, cmd):
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [DB])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log: True)
    monkeypatch.setattr(routes.sidecars, "start_pod", lambda *a, **k: ["pod"])
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda *a, **k: None)
    logs = []
    return asyncio.run(routes._start_sidecars_if_needed(cmd, "k", tmp_path, tmp_path, logs.append)), logs


def test_native_command_gets_env_prefix(monkeypatch, tmp_path):
    _env(tmp_path, "POSTGRES_HOST=db\n")
    cmd, logs = _run(monkeypatch, tmp_path, ["python", "manage.py", "runserver"])
    assert cmd == ["POSTGRES_HOST=127.0.0.1", "python", "manage.py", "runserver"] and logs


def test_native_command_without_service_hosts_is_unchanged(monkeypatch, tmp_path):
    _env(tmp_path, "POSTGRES_HOST=localhost\n")
    cmd, logs = _run(monkeypatch, tmp_path, ["python", "manage.py", "runserver"])
    assert cmd == ["python", "manage.py", "runserver"] and not logs


def test_docker_app_keeps_pod_path(monkeypatch, tmp_path):
    _env(tmp_path, "POSTGRES_HOST=db\n")
    cmd, _ = _run(monkeypatch, tmp_path, ["docker", "run", "img"])
    assert cmd[:2] == ["docker", "run"] and "POSTGRES_HOST=127.0.0.1" not in cmd


def test_django_sqlite_project_without_compose_is_unaffected(monkeypatch, tmp_path):
    """A Django repo that works today (sqlite, no compose file) never reaches the new code path."""
    (tmp_path / "manage.py").write_text("print('x')\n", encoding="utf-8")
    _env(tmp_path, "DJANGO_SETTINGS_MODULE=app.settings\nDATABASE_URL=sqlite:///db.sqlite3\nREDIS_URL=redis://redis:6379\n")
    assert sidecars.infra_services(tmp_path) == []
    cmd = ["python", "manage.py", "runserver", "0.0.0.0:8000"]
    out = asyncio.run(routes._start_sidecars_if_needed(list(cmd), "k", tmp_path, tmp_path, lambda m: None))
    assert out == cmd
