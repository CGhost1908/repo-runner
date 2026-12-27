"""Fix #794: uygulama kendi gizli degerini "en az N karakter" diye reddediyor, ornek dosya bos birakiyor (mx-space/core).

Hata cumlesi apps/core/src/utils/secret-storage-config.ts'ten; `[dev] fatal:` onu ve son satir c49e348.log:634,647'den.
"""
import pytest

from backend.services import local_secret
from backend.services import named_env_retry as mer

TOO_SHORT = ("[dev] fatal: Error: JWT_SECRET must be at least 32 characters; preserve existing secrets or use upgrade:rotate-jwt "
             "during maintenance")
LOG = ["--> Step 4: Launching application (Port: 8308)...", TOO_SHORT, "    at assertSecretStorageConfig (file:///app/x.mjs:1:1)",
       "[dev] server exited (code=1, signal=null); waiting for file changes..."]


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "core"
    root.mkdir()
    (root / ".env.example").write_text("# Required: a private JWT secret of at least 32 characters. Preserve an existing value.\n"
                                       "JWT_SECRET=\nALLOWED_ORIGINS=innei.ren\n", encoding="utf-8")
    return root


def test_the_apps_own_secret_is_generated_once_and_not_logged(repo):
    run = {}
    env, source = mer.plan(run, LOG, repo, repo, True)
    assert list(env) == ["JWT_SECRET"] and len(env["JWT_SECRET"]) >= 32 and env["JWT_SECRET"] not in source
    assert mer.plan(run, LOG, repo, repo, True) is None


def test_the_value_is_as_long_as_the_app_asks(repo):
    line = "SESSION_SECRET must be at least 64 characters long"
    assert len(local_secret.replace_rejected({}, [line], repo, [])["SESSION_SECRET"]) >= 64


def test_a_repo_command_that_makes_a_shorter_value_is_not_used(repo):
    (repo / ".env.example").write_text("# openssl rand -hex 16\nSESSION_SECRET=\n", encoding="utf-8")
    line = "SESSION_SECRET must be at least 64 characters long"
    assert len(local_secret.replace_rejected({}, [line], repo, [repo / ".env.example"])["SESSION_SECRET"]) >= 64


@pytest.mark.parametrize("line", [
    "STRIPE_SECRET_KEY must be at least 32 characters",          # dis hizmet
    "DB_PASSWORD must be at least 12 characters",                # baska surecin parolasi
    "ENCRYPT_KEY must be at least 32 characters",                # kalici veriyi sifreler: her kosuda degismemeli
    "JWT_SECRET should be at least 32 characters for security",  # uyari, acilisi durdurmaz
    "JWT_SECRET is set; USERNAME must be at least 3 characters",
    "JWT_SECRET must be at least 4096 characters",
])
def test_other_values_are_not_invented(repo, line):
    assert local_secret.replace_rejected({}, [line], repo, []) == {}


@pytest.mark.parametrize("line", [
    '{"message":"  - AUTH_SESSION_SECRET: must be at least 32 characters when AUTH_MODE != none","level":"ERROR"}',  # hononeko/miru
    "AUTH_SESSION_SECRET: String must contain at least 32 character(s)",  # Zod
])
def test_colon_after_the_name_fix809(repo, line):
    env, _ = mer.plan({}, ["--> Step 4: Launching application (Port: 8308)...", line], repo, repo, True)
    assert list(env) == ["AUTH_SESSION_SECRET"] and len(env["AUTH_SESSION_SECRET"]) >= 32
