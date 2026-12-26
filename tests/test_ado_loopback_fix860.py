"""Fix #860: yerel surece verilen .NET baglanti dizesinde yan servis adi 127.0.0.1 olur (EdiWang/Moonglade 92fbbb4)."""
import pytest

from backend.services.sidecars import compose_app_host_env, loopback_value, remap_env

KEY = "ConnectionStrings__MoongladeDatabase"
COMPOSE = """services:
  web:
    build: .
    environment:
      ConnectionStrings__MoongladeDatabase: "Host=database;Port=5432;Database=moonglade;Username=postgres;Password=x@9;"
      ConnectionStrings__DatabaseProvider: "PostgreSql"
  database:
    image: postgres:18-alpine
"""


@pytest.mark.parametrize("value, expected", [
    ("Host=database;Port=5432;Database=database;", "Host=127.0.0.1;Port=5432;Database=database;"),
    ("Database=x;Server=tcp:database,1433;User Id=sa", "Database=x;Server=tcp:127.0.0.1,1433;User Id=sa"),
    ("Data Source=database", "Data Source=127.0.0.1"),
    ("Host=localhost;Database=database;", None), ("Host=database.example.com;Database=x", None), ("PostgreSql", None)])
def test_only_the_host_part_changes(value, expected):
    assert loopback_value(KEY, value, {"database"}) == expected


def test_compose_connection_string_is_rewritten_for_the_native_app(tmp_path):
    (tmp_path / "compose.yaml").write_text(COMPOSE, encoding="utf-8")
    env = compose_app_host_env(tmp_path, [{"name": "database"}], [])
    assert env == {KEY: "Host=127.0.0.1;Port=5432;Database=moonglade;Username=postgres;Password=x@9;"}


def test_moved_port_is_followed():
    moved = remap_env({KEY: "Host=127.0.0.1;Port=5432;Database=x"}, {5432: 5499})
    assert moved == {KEY: "Host=127.0.0.1;Port=5499;Database=x"}
