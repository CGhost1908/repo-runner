"""Fix #492: `os.Getenv("DB_HOST")` ... okuyan Go uygulamasina atilabilir PostgreSQL ve girisi."""
import asyncio

import pytest

from backend.api import routes
from backend.services import sidecars

# mukulmantosh/go-ecommerce-app internal/database/client.go kesiti
CLIENT = '''package database
import (
	"gorm.io/driver/postgres"
	"gorm.io/driver/sqlite"
	"os"
)
func NewDBClient() (DBClient, error) {
	dbHost := os.Getenv("DB_HOST")
	dbUsername := os.Getenv("DB_USERNAME")
	dbPassword := os.Getenv("DB_PASSWORD")
	dbName := os.Getenv("DB_NAME")
	dbPort := os.Getenv("DB_PORT")
}
'''
README = "docker run --name ecommerce-local-db -p 5432:5432 -e POSTGRES_PASSWORD=******** -d postgres\n- JWT_SECRET\n- DB_HOST\n"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "internal" / "database").mkdir(parents=True)
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    (tmp_path / "internal" / "database" / "client.go").write_text(CLIENT, encoding="utf-8")
    return tmp_path


def test_container_app_gets_the_generated_login(repo):
    (svc,) = sidecars.infra_services(repo)
    env = dict(e.split("=", 1) for e in svc["env"])
    app = svc["app_env"]
    assert app["DB_PORT"] == "5432" and app["DB_USERNAME"] == env["POSTGRES_USER"] and app["DB_NAME"] == env["POSTGRES_DB"]
    assert app["DB_PASSWORD"] == env["POSTGRES_PASSWORD"] and len(app["DB_PASSWORD"]) >= 16 and "JWT_SECRET" not in app
    assert sidecars.infra_services(repo) == [svc]  # ayni surecte ayni parola
    assert "DB_HOST=127.0.0.1" in sidecars.join_pod(["docker", "run", "golang:1"], repo, [svc])


def test_native_app_gets_the_same_login(monkeypatch, repo):
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log: True)
    monkeypatch.setattr(sidecars, "start_pod", lambda *a: ["pod"])
    monkeypatch.setattr(routes.process_runner, "release_previous", lambda key: None)
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda key, names: None)
    logs = []
    cmd = asyncio.run(routes._start_sidecars_if_needed(["go", "run", "."], "r492", repo, repo, logs.append))
    assert "DB_PORT=5432" in cmd and cmd[-3:] == ["go", "run", "."]
    password = sidecars.infra_services(repo)[0]["app_env"]["DB_PASSWORD"]
    assert f"DB_PASSWORD={password}" in cmd and not any(password in line for line in logs)


@pytest.mark.parametrize("change", ["compose", "env", "readme", "driver", "field"])
def test_any_missing_signal_means_no_change(repo, change):
    client = repo / "internal" / "database" / "client.go"
    if change == "compose":
        (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    elif change == "env":
        (repo / ".env").write_text("DB_HOST=db.example.com\n", encoding="utf-8")
    elif change == "readme":
        (repo / "README.md").write_text("hello\n", encoding="utf-8")
    elif change == "driver":
        client.write_text(CLIENT.replace("driver/postgres", "driver/clickhouse"), encoding="utf-8")
    else:
        client.write_text(CLIENT.replace('"DB_PASSWORD"', '"SECRET"'), encoding="utf-8")
    assert sidecars.infra_services(repo) == []
