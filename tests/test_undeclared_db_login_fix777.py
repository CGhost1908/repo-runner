"""Fix #777: compose veritabani kullanicisini bildirmiyorsa yan servis, uygulamanin acik ve TEK degerli ayariyla acilir.

exa-studio/ApiVault: `FATAL: role "apivault" does not exist`; kok compose'taki `database` yalniz imaj yaziyor, uygulama
backend/.env.dev'den DB_USER=apivault aliyor.
"""
import pytest

from backend.services import sidecars

COMPOSE = "services:\n  database:\n    image: postgis/postgis:15-3.3\n    ports: ['5432:5432']\n  server:\n    build: ./backend\n"
ENV = ("DB_ENGINE=django.contrib.gis.db.backends.postgis\nDB_HOST=db_postgis_apivault\nDB_NAME=apivault\nDB_USER=apivault\n"
       "DB_PASSWORD=apivault\nDB_PORT=5432\n")
LOGIN = {"POSTGRES_USER": "apivault", "POSTGRES_PASSWORD": "apivault", "POSTGRES_DB": "apivault"}
TRUST = {"POSTGRES_HOST_AUTH_METHOD": "trust"}


def _env(root, name="database", **files):
    for rel, text in {"docker-compose.yml": COMPOSE, **files}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    service = next(s for s in sidecars.infra_services(root) if s["name"] == name)
    return dict(e.split("=", 1) for e in service["env"])


def test_database_opens_with_the_login_the_app_uses(tmp_path):
    assert _env(tmp_path, **{"backend/.env.dev": ENV}) == LOGIN


def test_overlay_named_by_compose_file_is_read(tmp_path):
    overlay = "services:\n  database:\n    environment:\n      - POSTGRES_USER=apivault\n      - POSTGRES_DB=apivault\n      - POSTGRES_PASSWORD=apivault\n"
    assert _env(tmp_path, **{".env.dev": "COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml\n", "docker-compose.dev.yml": overlay}) == LOGIN


def test_database_url_and_missing_password(tmp_path):
    assert _env(tmp_path, **{"backend/.env.example": "DATABASE_URL=postgres://ali:pw1@database:5432/shop\n"}) == {
        "POSTGRES_USER": "ali", "POSTGRES_PASSWORD": "pw1", "POSTGRES_DB": "shop"}
    assert _env(tmp_path, **{"backend/.env.example": "DB_USER=ali\nDB_NAME=shop\nDB_HOST=localhost\n"}) == {
        "POSTGRES_USER": "ali", "POSTGRES_DB": "shop", **TRUST}


def test_mysql_follows_the_same_rule(tmp_path):
    compose = "services:\n  db:\n    image: mysql:8\n    ports: ['3306:3306']\n"
    env = _env(tmp_path, "db", **{"docker-compose.yml": compose, "backend/.env.example": "DB_USER=ali\nDB_PASSWORD=pw1\nDB_NAME=shop\nDB_HOST=db\n"})
    assert {k: env.get(k) for k in ("MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE")} == {
        "MYSQL_USER": "ali", "MYSQL_PASSWORD": "pw1", "MYSQL_DATABASE": "shop"}


@pytest.mark.parametrize("files", [
    {"backend/.env.dev": ENV, "worker/.env.dev": ENV.replace("DB_USER=apivault", "DB_USER=other")},               # celiski
    {"backend/.env": ENV.replace("db_postgis_apivault", "db.example.com")},                                        # uzak
    {"backend/.env.dev": ENV, "backend/.env": "DATABASE_URL=postgres://u:p@ep-1.neon.tech/main\n"},               # gercek adres
    {"backend/.env.dev": ENV.replace("django.contrib.gis.db.backends.postgis", "django.db.backends.mysql")},       # baska surucu
    {"backend/.env.dev": ENV, "docker-compose.yml": COMPOSE + "  second:\n    image: postgres:16\n"},              # iki postgres
])
def test_unclear_or_remote_settings_change_nothing(tmp_path, files):
    assert _env(tmp_path, **files) == TRUST


def test_declared_values_are_never_overridden(tmp_path):
    declared = COMPOSE.replace("    ports", "    environment:\n      POSTGRES_USER: owner\n    ports", 1)
    assert _env(tmp_path, **{"docker-compose.yml": declared, "backend/.env.dev": ENV})["POSTGRES_USER"] == "owner"
