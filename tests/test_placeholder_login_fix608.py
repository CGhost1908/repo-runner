"""Fix #608: yer tutucu veritabani girisi yan servisin gercek girisiyle degisir. Satirlar yfge/ai-video-studio'dan. Docker yok."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import placeholder_login as pl, sidecars

ENV = "# 数据库配置\nDATABASE_URL=mysql+pymysql://username:password@localhost:3306/ai_video_studio\nALGORITHM=HS256\n"
COMPOSE = """services:
  ai-video-mysql:
    image: mysql:8.0
    container_name: ai-video-mysql
    environment:
      MYSQL_ROOT_PASSWORD: ai-video
      MYSQL_DATABASE: ai_video_studio
    ports:
      - "13306:3306"
  ai-video-backend:
    build:
      context: ../ai-pic-backend
    env_file:
      - .env
"""
REAL = "mysql+pymysql://root:ai-video@127.0.0.1:13306/ai_video_studio"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "docker-compose.dev.yml").write_text(COMPOSE, encoding="utf-8")
    app = tmp_path / "ai-pic-backend"
    app.mkdir()
    (app / ".env").write_text(ENV, encoding="utf-8")
    return tmp_path


def _mysql(*env, pairs=((3306, 3306),)):
    return {"name": "db", "image": "mysql:8.0", "env": list(env), "port_pairs": list(pairs)}


def _one(tmp_path, text, infra, given=()):
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    return pl.env((tmp_path,), infra, given)


def _start(repo, monkeypatch, **kw):
    logs = []
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(sidecars, "start_pod", lambda *a, **k: ["rr_pod_x"])
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(release_previous=lambda k: False, track_containers=lambda k, n: None))
    cmd = asyncio.run(routes._start_sidecars_if_needed(["uvicorn", "app.main:app"], "r", repo / "ai-pic-backend", repo, logs.append, **kw))
    return cmd, "\n".join(logs)


def test_server_gets_the_sidecars_login_and_the_password_is_not_logged(repo, monkeypatch):
    cmd, logs = _start(repo, monkeypatch)
    assert f"DATABASE_URL={REAL}" in cmd
    assert "DATABASE_URL" in logs and "root:" not in logs


def test_value_given_by_the_user_wins(repo, monkeypatch):
    cmd, _ = _start(repo, monkeypatch, explicit_env={"DATABASE_URL": "mysql://me:x@10.0.0.5/db"})
    assert not any(t.startswith("DATABASE_URL=") for t in cmd)


def test_schema_step_logs_in_with_the_same_account(repo, monkeypatch):
    app, seen = repo / "ai-pic-backend", {}
    (app / "alembic" / "versions").mkdir(parents=True)
    (app / "alembic" / "versions" / "1.py").write_text("", encoding="utf-8")
    (app / "alembic.ini").write_text("[alembic]\nscript_location = alembic\n", encoding="utf-8")
    (repo / "docker" / "backend-entrypoint.sh").write_text("alembic upgrade head\n", encoding="utf-8")
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(_containers={"r": [sidecars.pod_name(repo)]}))
    monkeypatch.setattr(sidecars, "pod_host_ports", lambda pod: {3306: 13306})
    monkeypatch.setattr(routes.subprocess, "run", lambda cmd, **k: seen.update(k["env"]) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    asyncio.run(routes._schema_step("r", "uvicorn app.main:app", app, repo, None, {}, None, lambda m: None,
                                    server_cmd=[f"DATABASE_URL={REAL}", "uvicorn", "app.main:app"]))
    assert seen["DATABASE_URL"] == REAL


@pytest.mark.parametrize("url", [
    "mysql://username:password@db.example.com:3306/x",      # uzak sunucu
    "mysql://alice:s3cret@localhost:3306/x",                # gercek gorunen kullanici
    "postgresql://username:password@localhost:5432/x",      # pod'da postgres yok
])
def test_other_addresses_are_untouched(tmp_path, url):
    assert _one(tmp_path, f"DATABASE_URL={url}\n", [_mysql("MYSQL_ROOT_PASSWORD=r")]) == {}


def test_login_that_already_matches_is_untouched(tmp_path):
    infra = [_mysql("MYSQL_USER=user", "MYSQL_PASSWORD=password", "MYSQL_ROOT_PASSWORD=r")]
    assert _one(tmp_path, "DATABASE_URL=mysql://user:password@localhost/x\n", infra) == {}


def test_two_databases_of_a_kind_are_ambiguous(tmp_path):
    infra = [_mysql("MYSQL_ROOT_PASSWORD=a"), {**_mysql("MYSQL_ROOT_PASSWORD=b"), "name": "db2"}]
    assert _one(tmp_path, "DATABASE_URL=mysql://username:password@localhost/x\n", infra) == {}


def test_password_is_escaped_and_query_kept(tmp_path):
    infra = [{"name": "pg", "image": "postgres:16", "env": ["POSTGRES_PASSWORD=p@s/s"], "port_pairs": [(5433, 5432)]}]
    got = _one(tmp_path, 'DATABASE_URL="postgresql://your_username:your_password@pg:5432/mydb?schema=public"\n', infra)
    assert got == {"DATABASE_URL": "postgresql://postgres:p%40s%2Fs@127.0.0.1:5433/postgres?schema=public"}


def test_separate_fields(tmp_path):
    text = "DB_HOST=localhost\nDB_PORT=3306\nDB_USER=your_db_user\nDB_PASSWORD=your_password\nDB_NAME=x\n"
    infra = [_mysql("MYSQL_USER=app", "MYSQL_PASSWORD=pw", "MYSQL_DATABASE=shop", pairs=((3307, 3306),))]
    assert _one(tmp_path, text, infra) == {"DB_USER": "app", "DB_PASSWORD": "pw", "DB_HOST": "127.0.0.1", "DB_PORT": "3307", "DB_NAME": "shop"}
    assert _one(tmp_path, text, infra, given=["DB_USER"]) == {}
