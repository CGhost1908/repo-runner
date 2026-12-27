"""Fix #746: yan servisin adiyla ayni olan kullanici adi / parola / surucu degeri konak sayilmaz (ardinbig/storm-api)."""
import pytest

from backend.services import compose_native_env, sidecars

DB = {"name": "database", "aliases": ["postgres"]}


def test_storm_api_keeps_its_credentials(tmp_path):
    (tmp_path / ".env").write_text("POSTGRES_DB=stormdb\nPOSTGRES_USER=postgres\nPOSTGRES_PASSWORD=postgres\nPOSTGRES_HOST=postgres\n"
                                   "DATABASE_URL=postgres://postgres:postgres@database:5432/stormdb\n", encoding="utf-8")
    assert sidecars.native_host_env(tmp_path, [DB]) == {
        "POSTGRES_HOST": "127.0.0.1", "DATABASE_URL": "postgres://postgres:postgres@127.0.0.1:5432/stormdb"}


@pytest.mark.parametrize("key", ["DB_USERNAME", "PGPASSWORD", "MYSQL_DATABASE", "DB_NAME", "DBUSER", "DB_CONNECTION", "DB_ENGINE"])
def test_bare_name_in_these_keys_is_not_a_host(key):
    assert sidecars.loopback_value(key, "postgres", {"postgres"}) is None


@pytest.mark.parametrize("key", ["DB_HOST", "PGHOST", "DB_HOSTNAME", "DATABASE_SERVER", "REDIS"])
def test_host_keys_still_follow_the_sidecar(key):
    assert sidecars.loopback_value(key, "postgres", {"postgres"}) == "127.0.0.1"


def test_compose_environment_keeps_the_user_too(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  app:\n    build: .\n    environment:\n      DB_USER: postgres\n      DB_HOST: postgres\n"
        "  database:\n    image: postgres\n    container_name: postgres\n", encoding="utf-8")
    got = compose_native_env.app_environment(tmp_path, [DB], [])
    assert got == {"DB_USER": "postgres", "DB_HOST": "127.0.0.1"}
    assert "DB_USER" not in sidecars.compose_app_host_env(tmp_path, [DB], [])
