"""Fix #523/#524: deponun komutuyla yerelde uretilmesini soyledigi anahtar ve yayin kosuluna takilan yerel kosu."""
import asyncio
import re
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import local_secret
from backend.services import named_env_retry as mer

# arumes31/whois 9eef2ae gunlugu ve .env.example / README kesitleri
WHOIS = ['{"level":"fatal","ts":"2026-12-17T00:34:01.738Z","caller":"server/main.go:41","msg":"config load failed",'
         '"error":"SECRET_KEY environment variable is required","stacktrace":"main.main\\n\\t/app/cmd/server/main.go:41"}',
         "exit status 1", "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
PROD = [WHOIS[0].replace("SECRET_KEY environment variable is required", "CONFIG_USER must be changed for production"), *WHOIS[1:]]
SAMPLE = ("PORT=5000\nCONFIG_USER=\nCONFIG_PASS=\n# Generate with: openssl rand -hex 32\nSECRET_KEY=\n\n"
          "ENVIRONMENT=production\nMAXMIND_LICENSE_KEY=\n")


def _whois(repo):
    for name in (".env.example", ".env"):
        (repo / name).write_text(SAMPLE, encoding="utf-8")
    (repo / "README.md").write_text("REDIS_HOST=localhost SECRET_KEY=$(openssl rand -hex 32) go run ./cmd/server\n",
                                    encoding="utf-8")


def test_key_is_generated_with_the_repos_own_command(tmp_path):
    _whois(tmp_path)
    env, source = mer.plan({}, WHOIS, tmp_path, tmp_path, True)
    assert list(env) == ["SECRET_KEY"] and re.fullmatch(r"[0-9a-f]{64}", env["SECRET_KEY"]) and source == ".env.example"
    assert mer.plan({}, WHOIS, tmp_path, tmp_path, True)[0] != env


@pytest.mark.parametrize("line,pattern", [
    ("AUTH_SECRET=$(openssl rand -base64 48)", r"[\w+/]{64}"),
    ("Set `AUTH_SECRET`: `python -c \"import secrets; print(secrets.token_hex(32))\"`", r"[0-9a-f]{64}"),
    ("AUTH_SECRET: node -e \"console.log(require('crypto').randomBytes(32).toString('hex'))\"", r"[0-9a-f]{64}"),
])
def test_readme_commands(tmp_path, line, pattern):
    (tmp_path / "README.md").write_text(line + "\n", encoding="utf-8")
    assert re.fullmatch(pattern, local_secret.generate(["AUTH_SECRET"], tmp_path, [])[0]["AUTH_SECRET"])


@pytest.mark.parametrize("name", ["STRIPE_SECRET_KEY", "OPENAI_API_KEY", "DISCORD_BOT_TOKEN", "GOOGLE_CLIENT_SECRET",
                                  "MAXMIND_LICENSE_KEY", "AWS_SECRET_ACCESS_KEY", "CONFIG_USER"])
def test_external_service_keys_are_never_invented(tmp_path, name):
    (tmp_path / "README.md").write_text(f"{name}=$(openssl rand -hex 32)\n", encoding="utf-8")
    assert local_secret.generate([name], tmp_path, []) == ({}, "")


@pytest.mark.parametrize("sample", [
    "# choose a strong random secret\nSECRET_KEY=\n",
    "# openssl rand -hex 32\nOTHER_KEY=\n\nSECRET_KEY=\n",
    "# openssl rand -hex 2\nSECRET_KEY=\n",
])
def test_no_explicit_command_for_this_name_means_no_value(tmp_path, sample):
    (tmp_path / ".env.example").write_text(sample, encoding="utf-8")
    # Fix #946 plan() icinde uygulamanin kendi bos sirrini yine de uretir; burada yalniz depo talimati denetlenir
    assert local_secret.generate(["SECRET_KEY"], tmp_path, [tmp_path / ".env.example"]) == ({}, "")


def test_production_only_check_switches_the_local_run_to_development(tmp_path):
    _whois(tmp_path)
    run = {mer.RETRY_KEY: [["SECRET_KEY"]], mer.ENV_KEY: {"SECRET_KEY": "x"}}
    assert mer.plan(run, PROD, tmp_path, tmp_path, True)[0] == {"ENVIRONMENT": "development"}
    run[mer.ENV_KEY] = {**run[mer.ENV_KEY], "ENVIRONMENT": "development"}
    assert mer.plan(run, PROD, tmp_path, tmp_path, True) is None
    (tmp_path / ".env").write_text("ENVIRONMENT=staging\n", encoding="utf-8")
    assert mer.plan({}, PROD, tmp_path, tmp_path, True) is None


def test_pipeline_uses_both_and_never_logs_the_key(tmp_path, monkeypatch):
    _whois(tmp_path)
    started = []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(list(cmd))
            log = WHOIS[:2] if len(started) == 1 else PROD[:2] if len(started) == 2 else []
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
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        is_standard=True, ai_requirements=None, entrypoint=None, services=[], detected_files=[], framework="go_docker",
        install_command=None, run_command='docker run --rm --name rr_whois_8301 -p 8301:5000 -e PORT=5000 golang:1 sh -c "go run ./cmd/server"'))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"w": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("w", RunRequest(port=8301)))
    assert len(started) == 3 and runs["w"]["is_healthy"] is True
    key = next(t for t in started[2] if t.startswith("SECRET_KEY=")).split("=", 1)[1]
    assert "ENVIRONMENT=development" in started[2] and len(key) == 64
    assert key not in "\n".join(runs["w"]["logs"]) and key not in (tmp_path / ".env").read_text(encoding="utf-8")
