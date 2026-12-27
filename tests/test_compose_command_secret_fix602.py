"""Fix #602: compose uygulama servisi anahtari baslatma komutunda uretiyorsa yerel surece de verilir (TruePPM/trueppm)."""
from backend.services.compose_native_env import app_environment
from backend.services.local_secret import from_shell

COMPOSE = r'''services:
  db:
    image: postgres:16-alpine
    environment: {POSTGRES_USER: trueppm, POSTGRES_PASSWORD: trueppm}
  api:
    build: {context: ., dockerfile: packages/api/Dockerfile}
    command: >
      sh -c "
        . /secrets/env &&
        K=$$(python -c 'import secrets; print(secrets.token_urlsafe(48))') &&
        [ -n \"$$K\" ] &&
        export JWT_SIGNING_KEY=\"$$K\" &&
        (umask 077 && printf %s \"$$K\" > \"$$TRUEPPM_JWT_SIGNING_KEY_FILE\") &&
        until python manage.py migrate_locked --drain-workers 120; do
          echo 'migrate failed, retrying in 2s...';
          sleep 2;
        done &&
        uvicorn trueppm_api.asgi:application --host 0.0.0.0 --port 8000 --reload"
    environment:
      DATABASE_URL: postgres://trueppm:trueppm@db:5432/trueppm
      TRUEPPM_REQUIRE_JWT_SIGNING_KEY: "1"
      TRUEPPM_JWT_SIGNING_KEY_FILE: /tmp/trueppm_jwt_signing_key
'''


def test_generated_key_accompanies_the_environment(tmp_path):
    (tmp_path / "packages" / "api").mkdir(parents=True)
    (tmp_path / "packages" / "api" / "Dockerfile").write_text("FROM python:3.13\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    first = app_environment(tmp_path, [{"name": "db"}], [])
    assert first["TRUEPPM_REQUIRE_JWT_SIGNING_KEY"] == "1" and len(first["JWT_SIGNING_KEY"]) == 64
    assert app_environment(tmp_path, [{"name": "db"}], [])["JWT_SIGNING_KEY"] != first["JWT_SIGNING_KEY"]
    assert "JWT_SIGNING_KEY" not in app_environment(tmp_path, [{"name": "db"}], [], ["JWT_SIGNING_KEY"])


def test_only_exported_random_local_names():
    assert list(from_shell('sh -c "export SECRET_KEY=$(openssl rand -hex 32) && run"')) == ["SECRET_KEY"]
    assert from_shell("K=$(openssl rand -hex 32) && run") == {}                      # export yok
    assert from_shell("export SECRET_KEY=$(cat /run/secrets/key) && run") == {}      # uretim degil
    assert from_shell('export STRIPE_SECRET_KEY="$(openssl rand -hex 32)" && run') == {}  # dis hizmet
