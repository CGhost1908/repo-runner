"""Fix #621: uygulama ornek degeri yer tutucu diye reddedip yenisinin uretilmesini istiyor (gnacho/netpulse 132ac7d)."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import local_secret, missing_env_retry
from backend.services import named_env_retry as mer

EXIT = "[ERROR] Application process exited unexpectedly (Exit code: 1)."
HEAD = "[netpulse] Configuración inválida (revisa server/.env):"
MISSING = [HEAD, "  - AUTH_PASS: Required", EXIT]  # 132ac7d.log:441-443
REJECTED = [HEAD, "  - AUTH_PASS: contains a placeholder value from .env.example; generate a real secret", EXIT]  # :541-543


def _repo(root):
    repo = root / "netpulse"
    (repo / "server-go").mkdir(parents=True)
    (repo / "server-go" / ".env.example").write_text("AUTH_USER=admin\nAUTH_PASS=cambia-esto      # hash bcrypt\n", encoding="utf-8")
    return repo


def test_rejected_sample_is_replaced_once_by_a_random_value(tmp_path):
    repo, run = _repo(tmp_path), {mer.RETRY_KEY: [["AUTH_PASS"]], mer.ENV_KEY: {"AUTH_PASS": "cambia-esto"},
                                 missing_env_retry.ENV_KEY: {"AUTH_PASS": "cambia-esto", "AUTH_USER": "admin"}}
    env, source = mer.plan(run, REJECTED, repo, repo, True)
    assert list(env) == ["AUTH_PASS"] and len(env["AUTH_PASS"]) == 32 and env["AUTH_PASS"] not in source
    assert run[missing_env_retry.ENV_KEY] == {"AUTH_USER": "admin"}
    assert mer.plan(run, REJECTED, repo, repo, True) is None


@pytest.mark.parametrize("name", ["ADGUARD_PASS", "DB_PASSWORD", "OPENAI_API_KEY", "STRIPE_SECRET_KEY", "OIDC_CLIENT_SECRET",
                                  "TELEGRAM_BOT_TOKEN", "SMTP_PASSWORD", "AUTH_TOKEN", "ACME_SECRET", "AUTH_USER"])
def test_values_owned_by_something_else_are_never_invented(tmp_path, name):
    assert local_secret.rejected_placeholders([REJECTED[1].replace("AUTH_PASS", name)], tmp_path / "netpulse") == []


@pytest.mark.parametrize("line", [
    "  - AUTH_PASS: Required",
    "AUTH_PASS uses the default value",  # uretilmesi istenmiyor
    "generate AUTH_PASS",  # reddedilen deger yok
])
def test_other_complaints_do_not_trigger(tmp_path, line):
    assert local_secret.rejected_placeholders([line], tmp_path) == []


def test_repo_named_secret_is_the_apps_own(tmp_path):
    line = REJECTED[1].replace("AUTH_PASS", "NETPULSE_SECRET")
    assert local_secret.rejected_placeholders([line], tmp_path / "netpulse") == ["NETPULSE_SECRET"]


def test_pipeline_sample_then_random_value_without_logging_it(tmp_path, monkeypatch):
    repo, started = _repo(tmp_path), []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(list(cmd))
            log = [MISSING[:2], REJECTED[:2], []][len(started) - 1]
            for ln in log:
                log_cb(ln)
            dead = 1 if log else None
            return SimpleNamespace(poll=lambda: dead, returncode=dead)

        def free_port(self, *a):
            return []

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return len(started) == 3

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: repo)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        is_standard=True, ai_requirements=None, entrypoint=None, services=[], detected_files=[], framework="dockerfile",
        install_command=None, run_command="docker run --rm --name rr_netpulse_8301 -p 8301:3000 -e PORT=3000 rr_netpulse"))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"n": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("n", RunRequest(port=8301)))
    assert len(started) == 3 and runs["n"]["is_healthy"] is True
    assert "AUTH_PASS=cambia-esto" in started[1]
    value = next(t for t in started[2] if t.startswith("AUTH_PASS=")).split("=", 1)[1]
    assert len(value) == 32 and value == runs["n"][mer.ENV_KEY]["AUTH_PASS"]
    assert value not in "\n".join(runs["n"]["logs"])
    assert not any(value in p.read_text(encoding="utf-8", errors="ignore") for p in repo.rglob("*") if p.is_file())
