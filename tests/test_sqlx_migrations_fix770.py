"""Fix #770 (ardinbig/storm-api 555d809): compose yedi sqlx gocunun yalniz ilk dordunu init dosyasi olarak bagliyor; 005 `role`
sutununu ekliyor ve sunucu `Failed to seed super-admin account: Database error` yaziyordu. README: `sqlx migrate run`. Docker yok."""
import asyncio
import hashlib
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import sidecars, sqlx_migrate

FILES = {"001_init.sql": "CREATE TABLE users (id UUID PRIMARY KEY);\n", "002_agent_station_link.sql": "ALTER TABLE a ADD b INT;",
         "005_system_user_roles.sql": "ALTER TABLE users ADD COLUMN role TEXT;\n-- son"}
MAIN = "//! `sqlx::migrate!` kullanmaz: psql stormdb < ./migrations/001_init.sql\nlet pool = storm_api::db::connection::create_pool(&env_or(\"DATABASE_URL\", \"\")).await;"


def _repo(root, main=MAIN, mounted=("001_init.sql", "002_agent_station_link.sql"), deps='sqlx = { version = "0.9.1" }'):
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "migrations").mkdir()
    (root / "Cargo.toml").write_text(f'[package]\nname = "storm-api"\n[dependencies]\n{deps}\n', encoding="utf-8")
    (root / "src" / "main.rs").write_text(main, encoding="utf-8")
    (root / "tests" / "db.rs").write_text('sqlx::migrate!("./migrations").run(&pool).await', encoding="utf-8")
    for name, text in FILES.items():
        (root / "migrations" / name).write_bytes(text.encode())
    mounts = "".join(f"      - ./migrations/{n}:/docker-entrypoint-initdb.d/{n}:ro\n" for n in mounted)
    (root / "compose.yml").write_text(
        "services:\n  database:\n    image: postgres:18-bookworm\n    environment:\n      POSTGRES_USER: postgres\n"
        "      POSTGRES_PASSWORD: postgres\n      POSTGRES_DB: stormdb\n    ports: ['5432:5432']\n"
        + (f"    volumes:\n{mounts}" if mounts else ""), encoding="utf-8")
    return root


def _apply(monkeypatch, repo, applied="", code=0, err=b""):
    calls, logs = [], []

    def run(cmd, **kw):
        calls.append((cmd, kw["input"].decode()))
        out = applied if "SELECT version" in calls[-1][1] else "\n".join(
            x[len("\\echo "):] for x in calls[-1][1].splitlines() if x.startswith("\\echo ")) if code == 0 else ""
        return SimpleNamespace(returncode=code if "SELECT version" not in calls[-1][1] else 0, stdout=out.encode(), stderr=err)

    monkeypatch.setattr(sqlx_migrate.subprocess, "run", run)
    infra = sidecars.infra_services(repo)
    names = [f"rr_{s['name']}" for s in infra] + ["rr_pod"]
    sqlx_migrate.apply(infra, names, repo, repo, logs.append)
    return calls, logs


def test_only_what_compose_did_not_apply_is_run_and_everything_is_recorded(monkeypatch, tmp_path):
    calls, logs = _apply(monkeypatch, _repo(tmp_path / "r"))
    cmd, script = calls[-1]
    assert cmd[:4] == ["docker", "exec", "-i", "rr_database"] and "psql" in cmd[-1] and "postgres:postgres" not in " ".join(cmd)
    assert "ADD COLUMN role" in script and "CREATE TABLE users" not in script and "ADD b INT" not in script
    for name, text in FILES.items():                                      # uygulama sonradan kendisi calistirirsa cakismaz
        assert f"decode('{hashlib.sha384(text.encode()).hexdigest()}'" in script
    assert "VALUES (5, 'system user roles', TRUE" in script and "-- son\n;" in script
    assert script.index("BEGIN;") < script.index("ADD COLUMN role") < script.index("VALUES (5") < script.index("COMMIT;")
    assert any("[MIGRATE]" in x and "1" in x and "#770" in x for x in logs)


def test_without_init_mounts_all_run_in_order(monkeypatch, tmp_path):
    script = _apply(monkeypatch, _repo(tmp_path / "r", mounted=()))[0][-1][1]
    assert script.index("CREATE TABLE users") < script.index("ADD b INT") < script.index("ADD COLUMN role")


def test_recorded_versions_are_not_run_again(monkeypatch, tmp_path):
    calls, _ = _apply(monkeypatch, _repo(tmp_path / "r"), applied="1\n2\n5\n")
    assert len(calls) == 1


def test_failure_is_only_a_warning(monkeypatch, tmp_path):
    _, logs = _apply(monkeypatch, _repo(tmp_path / "r"), code=3, err=b'psql:<stdin>:9: ERROR:  relation "users" already exists\n')
    assert "[WARNING]" in logs[-1] and "already exists" in logs[-1]


@pytest.mark.parametrize("main", ['sqlx::migrate!().run(&pool).await?;', 'Migrator::new(Path::new("./migrations")).await',
                                  'sqlx::raw_sql(include_str!("../migrations/001_init.sql"))'])
def test_app_that_migrates_itself_is_left_alone(monkeypatch, tmp_path, main):
    assert _apply(monkeypatch, _repo(tmp_path / "r", main=main))[0] == []


@pytest.mark.parametrize("change", [
    lambda r: (r / "Cargo.toml").write_text("[package]\nname='x'\n[dependencies]\ndiesel = '2'\n", encoding="utf-8"),
    lambda r: (r / "migrations" / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8"),             # refinery
    lambda r: (r / "migrations" / "006_x.sql").write_text("-- migrate:up\nSELECT 1;\n-- migrate:down\n", encoding="utf-8"),  # dbmate
    lambda r: (r / "sqlx.toml").write_text('[migrate]\ntable-name = "x"\n', encoding="utf-8"),
    lambda r: (r / "compose.yml").write_text("services:\n  c:\n    image: redis:8\n", encoding="utf-8"),
])
def test_other_layouts_are_left_alone(monkeypatch, tmp_path, change):
    repo = _repo(tmp_path / "r")
    change(repo)
    assert _apply(monkeypatch, repo)[0] == []


def test_down_files_and_no_transaction(monkeypatch, tmp_path):
    repo = _repo(tmp_path / "r", mounted=())
    (repo / "migrations" / "006_idx.up.sql").write_text("-- no-transaction\nCREATE INDEX CONCURRENTLY i ON users(id);", encoding="utf-8")
    (repo / "migrations" / "006_idx.down.sql").write_text("DROP INDEX i;", encoding="utf-8")
    script = _apply(monkeypatch, repo)[0][-1][1]
    assert "DROP INDEX" not in script and "VALUES (6, 'idx', TRUE" in script
    assert "BEGIN;" not in script[script.index("VALUES (5"):]


@pytest.mark.parametrize("shared", [False, True])
def test_step_runs_after_the_pod_and_before_the_server(monkeypatch, tmp_path, shared):
    repo, order = _repo(tmp_path / "r"), []
    monkeypatch.setattr(routes.sidecars, "start_pod", lambda *a, **k: order.append("pod") or ["rr_database", "rr_pod"])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(sqlx_migrate, "apply", lambda infra, names, svc, root, log: order.append((infra[0]["name"], names[0], svc)))

    async def native(cmd, *_a):
        return cmd

    monkeypatch.setattr(routes, "_with_native_sidecar_env", native)
    pod = None
    if shared:
        pod = routes.shared_pod.SharedPod()
        pod.names, pod.infra, pod.owner = ["rr_database", "rr_pod"], sidecars.infra_services(repo), "r"
    asyncio.run(routes._start_sidecars_if_needed(["cargo", "run"], "r:api", repo, repo, lambda m: None, pod=pod))
    assert order == ([] if shared else ["pod"]) + [("database", "rr_database", repo)]
