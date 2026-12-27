"""Fix #482: SQL Server compose servisi yan servis sayilir; ayni kapsayici portunu isteyen test veritabani pod'a girmez."""
from types import SimpleNamespace

from backend.services import sidecars

# rafaelfgx/Architecture docker-compose.yaml
ARCH = '''services:
    web:
        image: architecture/web
        build: {context: .}
        environment:
            - SigningKey=58a97cd766d741e8a21b8d3c4279652469801dc8da844fa5bf80afeea85aa472
            - ConnectionStrings__Context=Server=architecture_database;Database=Database;User Id=sa;Password=P4ssW0rd!;TrustServerCertificate=true;
            - Serilog__WriteTo__1__Args__path=/app/logs/
    database:
        image: mcr.microsoft.com/mssql/server
        container_name: architecture_database
        environment: [ACCEPT_EULA=Y, MSSQL_SA_PASSWORD=P4ssW0rd!]
        ports: ["1433:1433"]
'''
SAFE = '''services:
  db-test:
    image: postgres:18
    environment: {POSTGRES_PASSWORD: x, POSTGRES_DB: test-db}
    ports: ["5433:5432"]
  db:
    image: postgres:18
    environment: {POSTGRES_PASSWORD: x, POSTGRES_DB: app}
    ports: ["5432:5432"]
'''


def _infra(tmp_path, text):
    (tmp_path / "docker-compose.yaml").write_text(text, encoding="utf-8")
    return sidecars.infra_services(tmp_path)


def test_sql_server_becomes_a_sidecar_and_the_app_gets_its_connection_string(tmp_path):
    (svc,) = _infra(tmp_path, ARCH)
    assert svc["image"] == "mcr.microsoft.com/mssql/server" and svc["port_pairs"] == [(1433, 1433)]
    assert svc["env"] == ["ACCEPT_EULA=Y", "MSSQL_SA_PASSWORD=P4ssW0rd!"] and svc["aliases"] == ["architecture_database"]
    env = sidecars.compose_app_env(tmp_path)
    assert list(env) == ["ConnectionStrings__Context"] and "Server=architecture_database;" in env["ConnectionStrings__Context"]


def test_default_port_and_tool_images():
    assert sidecars.default_port(sidecars._image_base("mcr.microsoft.com/mssql/server:2022-latest")) == 1433
    assert sidecars._is_infra_image(sidecars._image_base("mcr.microsoft.com/azure-sql-edge"))
    assert not sidecars._is_infra_image(sidecars._image_base("mcr.microsoft.com/mssql-tools"))
    assert not sidecars._is_infra_image(sidecars._image_base("example.com/my/server:1"))


def test_waits_until_recovery_is_complete(monkeypatch, tmp_path):
    logs = iter(["starting", "Recovery is complete. This is an informational message only."])
    seen = []

    def fake(args, timeout=0):
        out = next(logs) if args[0] == "logs" else ""
        seen.append(args[0])
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: None)
    sidecars.start_pod(tmp_path, _infra(tmp_path, ARCH), [(8080, 8080)])
    assert seen.count("logs") == 2


def test_test_database_on_the_same_container_port_is_left_out(tmp_path):
    assert [s["name"] for s in _infra(tmp_path, SAFE)] == ["db"]


def test_lone_test_named_database_stays(tmp_path):
    only = SAFE.split("  db:\n")[0]
    assert [s["name"] for s in _infra(tmp_path, only)] == ["db-test"]
