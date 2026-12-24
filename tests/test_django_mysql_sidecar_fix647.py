"""Fix #647: Django + MySQL, ayarlar baglantiyi ortamdan okuyor ve sablon yer tutucu veriyor -> uretilmis kimlikli mysql yan servisi."""
import pytest

from backend.services import disposable_db, django_mysql_sidecar, sidecars

# bitmakerla/estela estela-api: config/settings/base.py ve .env.example (degerler yer tutucu)
SETTINGS = """import environ
env = environ.Env()
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "HOST": env("DB_HOST"),
        "PORT": env("DB_PORT"),
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
    }
}
"""
ENV = "DB_NAME=estela_db\nDB_USER=dummy\nDB_PASSWORD=placeholder\nDB_HOST=db\nDB_PORT=port\n"


def _django(root, settings=SETTINGS, env=ENV, compose=None):
    f = root / "config" / "settings" / "base.py"
    f.parent.mkdir(parents=True)
    f.write_text(settings, encoding="utf-8")
    (root / "manage.py").write_text("# django\n", encoding="utf-8")
    if env is not None:
        (root / ".env.example").write_text(env, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")


def test_placeholder_env_template_gets_a_disposable_mysql(tmp_path):
    _django(tmp_path)
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == ["mysql:8.0"] and infra[0]["native_env"] is True
    app = infra[0]["app_env"]
    assert app["DB_HOST"] == "127.0.0.1" and app["DB_PORT"] == "3306" and app["DB_NAME"] == "estela_db"
    assert app["DB_USER"] == disposable_db.GENERATED_USER and app["DB_USER"] != "dummy"
    assert app["DB_PASSWORD"] and app["DB_PASSWORD"] != "placeholder"   # sablondaki deger kullanilmaz, uretilir
    assert f"MYSQL_PASSWORD={app['DB_PASSWORD']}" in infra[0]["env"] and "MYSQL_DATABASE=estela_db" in infra[0]["env"]
    assert infra[0]["port_pairs"] == [(3306, 3306)]


def test_the_template_port_may_also_be_the_standard_one_or_empty(tmp_path):
    _django(tmp_path, env=ENV.replace("DB_PORT=port", "DB_PORT=3306"))
    assert len(django_mysql_sidecar.services(tmp_path, [])) == 1


@pytest.mark.parametrize("env", [
    ENV.replace("DB_HOST=db", "DB_HOST=db.example.com"),      # gercek uzak sunucu (noktali ad)
    ENV.replace("DB_HOST=db", "DB_HOST=10.0.0.5"),            # IP
    ENV.replace("DB_HOST=db", "DB_HOST=localhost"),           # loopback: yer tutucu degil, baska kural
    ENV.replace("DB_PORT=port", "DB_PORT=3307"),              # baska sayisal port
    ENV.replace("DB_USER=dummy\n", ""),                       # bildirilmeyen anahtar
    None,                                                     # sablon yok
])
def test_real_or_missing_values_leave_everything_as_before(tmp_path, env):
    _django(tmp_path, env=env)
    assert sidecars.infra_services(tmp_path) == []


@pytest.mark.parametrize("change", [
    ('env("DB_USER")', '"root"'),                              # sabit deger: ortamdan okunmuyor
    ("django.db.backends.mysql", "django.db.backends.postgresql"),
    ("django.db.backends.mysql", "django.db.backends.sqlite3"),
])
def test_settings_that_do_not_qualify_are_untouched(tmp_path, change):
    _django(tmp_path, SETTINGS.replace(*change))
    assert django_mysql_sidecar.services(tmp_path, []) == []


def test_existing_mysql_or_compose_wins(tmp_path):
    _django(tmp_path)
    assert django_mysql_sidecar.services(tmp_path, [{"image": "mariadb:11"}]) == []
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: mysql:8.0\n", encoding="utf-8")
    assert [s["name"] for s in sidecars.infra_services(tmp_path)] == ["db"]


def test_docubot_shaped_sqlite_django_is_unchanged(tmp_path):
    # Abolfazlrwm/docubot: SQLite kullanan basarili Django; hicbir yan servis eklenmez
    _django(tmp_path, 'DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}\n',
            env="SECRET_KEY=dev\n")
    assert sidecars.infra_services(tmp_path) == []
