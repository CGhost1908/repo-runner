"""Fix #302: Django + settings with a literal local PostgreSQL DSN and no compose gets a postgres sidecar with those exact values."""
import pytest

from backend.services import django_pg_sidecar, sidecars

SETTINGS = """import os
DATABASES = {
    'default': {
        'ENGINE': "django.db.backends.postgresql",
        'NAME': os.getenv('DATABASE_NAME', 'appdb'),
        'USER': os.getenv('DATABASE_USER', 'dbuser'),
        'PASSWORD': os.getenv('DATABASE_PASSWORD', 'dbpass'),
        'HOST': os.getenv('DATABASE_HOST', 'localhost'),
        'PORT': os.getenv('DATABASE_PORT', '5432'),
    }
}
"""


def _django(root, settings=SETTINGS, rel="proj/settings/base.py", manage=True, compose=None):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(settings, encoding="utf-8")
    if manage:
        (root / "manage.py").write_text("# django\n", encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")


def test_getenv_defaults_become_sidecar_credentials(tmp_path):
    _django(tmp_path)
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == [django_pg_sidecar.IMAGE]
    assert infra[0]["env"] == ["POSTGRES_USER=dbuser", "POSTGRES_PASSWORD=dbpass", "POSTGRES_DB=appdb"]
    assert infra[0]["port_pairs"] == [(5432, 5432)] and "app_env" not in infra[0]


def test_literal_values_and_settings_py_at_top_level(tmp_path):
    body = ("DATABASES = {\n    'default': {\n        'ENGINE': 'django.contrib.gis.db.backends.postgis',\n"
            "        'NAME': 'gis',\n        'USER': 'gisuser',\n        'PASSWORD': 'gispw',\n        'HOST': '127.0.0.1',\n    }\n}\n")
    _django(tmp_path, body, rel="settings.py")
    assert django_pg_sidecar.credentials(tmp_path) == {"user": "gisuser", "password": "gispw", "name": "gis"}


@pytest.mark.parametrize("change", [
    ("os.getenv('DATABASE_PASSWORD', 'dbpass')", "os.getenv('DATABASE_PASSWORD')"),   # varsayilan yok
    ("os.getenv('DATABASE_HOST', 'localhost')", "os.getenv('DATABASE_HOST', 'db.example.com')"),  # uzak host
    ("os.getenv('DATABASE_PORT', '5432')", "os.getenv('DATABASE_PORT', '6543')"),     # baska port
    ("django.db.backends.postgresql", "django.db.backends.sqlite3"),                  # postgres degil
    ("import os", "import os, dj_database_url"),                                      # URL ile yapilandirilmis
])
def test_unmet_conditions_leave_behavior_unchanged(tmp_path, change):
    _django(tmp_path, SETTINGS.replace(*change))
    assert sidecars.infra_services(tmp_path) == []


def test_not_django_or_compose_postgres_untouched(tmp_path):
    _django(tmp_path, manage=False)
    assert sidecars.infra_services(tmp_path) == []
    (tmp_path / "manage.py").write_text("x", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text("services:\n  database:\n    image: postgres:16-alpine\n", encoding="utf-8")
    infra = sidecars.infra_services(tmp_path)
    assert len(infra) == 1 and infra[0]["name"] == "database" and "dbuser" not in " ".join(infra[0]["env"])


def test_tests_and_vendored_settings_are_ignored(tmp_path):
    _django(tmp_path, rel="tests/settings.py")
    assert sidecars.infra_services(tmp_path) == []
