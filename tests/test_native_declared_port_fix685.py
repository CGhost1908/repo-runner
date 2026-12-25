"""Fix #685: compose `environment:` portu (kapsayici ici) yerel uygulamaya yayimlanan ana makine portu olarak verilir."""
import asyncio

import pytest

from backend.api import routes
from backend.services import dotenv_override, sidecars

# katayama8000/axum-ddd-rust compose.mysql.yml (751ecea): uygulama 127.0.0.1:3306'yi aradi, db 3309'daydi -> PoolTimedOut
COMPOSE = """services:
  server:
    build: {{context: ./srv}}
    environment:
{env}
    depends_on: [db]
  db:
    image: mariadb:latest
    environment: {{MYSQL_ROOT_PASSWORD: password, MYSQL_DATABASE: mydatabase, MYSQL_USER: myuser, MYSQL_PASSWORD: mypassword}}
    ports: ["{ports}"]
"""
AXUM = {"MYSQL_HOST": "db", "MYSQL_USER": "myuser", "MYSQL_PASSWORD": "mypassword", "MYSQL_PORT": "3306"}


def _env(tmp_path, monkeypatch, env, ports="3309:3306", explicit=None, cmd=("cargo", "run")):
    lines = "\n".join(f"      {k}: {v}" for k, v in env.items())
    (tmp_path / "compose.mysql.yml").write_text(COMPOSE.format(env=lines, ports=ports), encoding="utf-8")
    monkeypatch.setattr(dotenv_override, "pin", lambda *a: [])
    for key in env:
        monkeypatch.delenv(key, raising=False)
    infra = sidecars.infra_services(tmp_path)
    out = asyncio.run(routes._with_native_sidecar_env(list(cmd), tmp_path, tmp_path, lambda m: None, explicit, infra, []))
    return dict(a.split("=", 1) for a in out if "=" in a)


def test_declared_port_next_to_a_sidecar_host_becomes_the_published_port(tmp_path, monkeypatch):
    got = _env(tmp_path, monkeypatch, AXUM)
    assert (got["MYSQL_HOST"], got["MYSQL_PORT"], got["MYSQL_USER"]) == ("127.0.0.1", "3309", "myuser")


def test_url_port_becomes_the_published_port(tmp_path, monkeypatch):
    got = _env(tmp_path, monkeypatch, {"DATABASE_URL": "mysql://myuser:mypassword@db:3306/mydatabase"})
    assert got["DATABASE_URL"] == "mysql://myuser:mypassword@127.0.0.1:3309/mydatabase"


@pytest.mark.parametrize("env,ports,key,value", [
    (AXUM, "3306:3306", "MYSQL_PORT", "3306"),                                    # ayni port: degisiklik yok
    ({**AXUM, "MYSQL_HOST": "db.example.com"}, "3309:3306", "MYSQL_PORT", "3306"),  # uzak adresin portuna dokunulmaz
    ({**AXUM, "METRICS_PORT": "3306"}, "3309:3306", "METRICS_PORT", "3306"),      # yan servis HOST'u olmayan port
    ({**AXUM, "MYSQL_PORT": "3307"}, "3309:3306", "MYSQL_PORT", "3307"),          # yan servisin portu degil
])
def test_other_ports_are_left_alone(tmp_path, monkeypatch, env, ports, key, value):
    assert _env(tmp_path, monkeypatch, env, ports).get(key, value) == value


def test_explicit_value_wins(tmp_path, monkeypatch):
    got = _env(tmp_path, monkeypatch, AXUM, explicit={"MYSQL_PORT": "3306"})
    assert got.get("MYSQL_PORT") != "3309"


def test_port_shared_by_two_sidecars_is_not_guessed():
    from backend.services.native_sibling_port import published_urls
    two = [{"port_pairs": [(5433, 5432)]}, {"port_pairs": [(5434, 5432)]}]
    url = {"DATABASE_URL": "postgres://u:p@127.0.0.1:5432/a"}
    assert published_urls(url, two) == url
