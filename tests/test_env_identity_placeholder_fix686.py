"""Fix #686: kimligi bos birakilmis OAuth/OIDC grubunun example.com adresi, bizim urettigimiz `.env`de ve compose'ta kullanilmaz."""
import pytest

from backend.api import routes
from backend.services import compose_full_env, compose_native_env, sidecars

# sbaerlocher/savvy .env.example 47-63 (751ecea): `OAUTH_CLIENT_ID must be set when OAuth is partially configured`
SAVVY = """OAUTH_CLIENT_ID=
OAUTH_CLIENT_SECRET=
OAUTH_ISSUER=https://auth.example.com/application/o/your-app/
OAUTH_REDIRECT_URL=http://localhost:3000/auth/oauth/callback
OAUTH_ADMIN_EMAILS=admin@example.com,admin2@example.com
ENABLE_LOCAL_LOGIN=true       # Set to false to disable email/password login (OAuth only)
"""
COMPOSE = """services:
  app:
    build: .
    ports: ['3000:3000']
    environment:
      OAUTH_CLIENT_ID: '${OAUTH_CLIENT_ID:-}'
      OAUTH_ISSUER: '${OAUTH_ISSUER:-}'
      OAUTH_REDIRECT_URL: '${OAUTH_REDIRECT_URL:-}'
"""


def _provision(root, template, user=None, own=None):
    (root / ".env.example").write_text(template, encoding="utf-8")
    (root / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (root / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    if own is not None:
        (root / ".env").write_text(own, encoding="utf-8")
    logs = []
    routes._sync_env_vars_to_files([root], user or {}, log_cb=logs.append, repo_root=root)
    return sidecars.read_dotenv(root / ".env"), logs


def _compose_values(root):
    return [compose_full_env.main_app_env(root, "/app"), compose_native_env.app_environment(root, [], []),
            sidecars.compose_variables(root)]


def test_placeholder_issuer_is_emptied_and_only_that(tmp_path):
    env, logs = _provision(tmp_path, SAVVY)
    assert env["OAUTH_ISSUER"] == ""
    assert env["OAUTH_REDIRECT_URL"].startswith("http://localhost") and env["OAUTH_ADMIN_EMAILS"].startswith("admin@")
    assert sum("OAUTH_ISSUER" in line and line.startswith("[ENV]") for line in logs) == 1


def test_compose_does_not_bring_the_template_value_back(tmp_path):
    _provision(tmp_path, SAVVY)
    for values in _compose_values(tmp_path):
        assert not values.get("OAUTH_ISSUER") and values["OAUTH_REDIRECT_URL"].startswith("http://localhost")


def test_second_run_keeps_the_same_result(tmp_path):
    _provision(tmp_path, SAVVY)
    env, _ = _provision(tmp_path, SAVVY)
    assert env["OAUTH_ISSUER"] == "" and not sidecars.compose_variables(tmp_path).get("OAUTH_ISSUER")


@pytest.mark.parametrize("template,key", [
    (SAVVY.replace("CLIENT_ID=", "CLIENT_ID=abc"), "OAUTH_ISSUER"),                     # kimlik dolu
    (SAVVY.replace("CLIENT_SECRET=", "CLIENT_SECRET=abc"), "OAUTH_ISSUER"),
    (SAVVY.replace("auth.example.com", "auth.savvy.io"), "OAUTH_ISSUER"),               # gercek adres
    (SAVVY.replace("auth.example.com", "myexample.com"), "OAUTH_ISSUER"),               # ayrilmis ad degil
    ("OAUTH_ISSUER=https://auth.example.com\n", "OAUTH_ISSUER"),                        # kimlik anahtari yok
    ("OAUTH_CLIENT_ID=\nPUBLIC_URL=https://app.example.com\n", "PUBLIC_URL"),           # grup disi
    ("SMTP_USERNAME=\nSMTP_PASSWORD=\nSMTP_HOST=smtp.example.com\n", "SMTP_HOST"),      # kimliksiz SMTP gecerli ayardir
    ("GITHUB_OAUTH_CLIENT_ID=\nOIDC_CLIENT_ID=x\nOIDC_ISSUER=https://a.example.org\n", "OIDC_ISSUER"),  # komsu grup
])
def test_everything_else_is_copied_as_is(tmp_path, template, key):
    env, _ = _provision(tmp_path, template)
    assert env[key] == sidecars.read_dotenv(tmp_path / ".env.example")[key] != ""


@pytest.mark.parametrize("url", ["https://sso.corp.example/realms/x", "auth.example.org:8443", "https://example.net"])
def test_all_reserved_names_count(tmp_path, url):
    env, _ = _provision(tmp_path, f"APP_OIDC_CLIENT_ID=''\nAPP_OIDC_ISSUER_URL=\"{url}\"  # sunucunuz\n")
    assert env["APP_OIDC_ISSUER_URL"].split("#")[0].strip() == ""


def test_user_env_file_and_user_values_are_not_touched(tmp_path):
    env, _ = _provision(tmp_path, SAVVY, own=SAVVY)
    assert env["OAUTH_ISSUER"].startswith("https://auth.example.com")
    assert sidecars.compose_variables(tmp_path)["OAUTH_ISSUER"].startswith("https://auth.example.com")


def test_group_the_user_filled_in_keeps_its_address(tmp_path):
    env, _ = _provision(tmp_path, SAVVY, user={"OAUTH_CLIENT_ID": "abc", "OAUTH_CLIENT_SECRET": "s"})
    assert env["OAUTH_ISSUER"].startswith("https://auth.example.com") and env["OAUTH_CLIENT_ID"] == "abc"
