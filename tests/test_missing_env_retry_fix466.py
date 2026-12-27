"""Fix #466: eksik ortam degiskeni adi gunlukte, ornek degeri depoda -> ayni komut o degerle yeniden denenir.

Kanit: netpulse, FileSync, redirectioneaza, whois, axum-ddd-rust gunluklerinin son satirlari. Surec/Docker/ag yok.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import named_env_retry as mer

EXIT = "[ERROR] Application process exited unexpectedly (Exit code: 1)."
NETPULSE = ["[netpulse] Configuración inválida (revisa server/.env):", "  - AUTH_PASS: Required", EXIT]
FILESYNC = ["RuntimeError: No signing secret: set SECRET_KEY, or start via docker compose (which provisions SECRET_FILE).", EXIT]
REDIRECT = ["utils.exceptions.SettingsError: ENCRYPT_KEY must be exactly 32 characters long", EXIT]


@pytest.mark.parametrize("lines,first", [
    (NETPULSE, "AUTH_PASS"), (FILESYNC, "SECRET_KEY"), (REDIRECT, "ENCRYPT_KEY"),
    (["MYSQL_USER must be set: NotPresent", "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace"],
     "MYSQL_USER"),
    (['{"level":"fatal","error":"SECRET_KEY environment variable is required"}', "exit status 1"], "SECRET_KEY"),
])
def test_names_from_real_logs(lines, first):
    assert mer.named_variables(lines)[0] == first


@pytest.mark.parametrize("line", [
    "$ docker run --rm -e SECRET_KEY=x img", "INFO loaded DATABASE_URL from env", "WEB_PORT is required",
    "[HINT] API_KEY is required", "module not found: foo"])
def test_harmless_or_reserved_names_are_ignored(line):
    assert mer.named_variables([line]) == []


def _netpulse(repo):
    (repo / "server-go").mkdir()
    (repo / "server-go" / ".env.example").write_text(
        "PORT=3000\nSESSION_SECRET=            # opcional\nAUTH_USER=admin\n"
        "AUTH_PASS=cambia-esto      # hash bcrypt en kv tras primer login\n", encoding="utf-8")


def test_nested_sample_value_without_its_comment(tmp_path):
    _netpulse(tmp_path)
    run = {}
    assert mer.plan(run, NETPULSE, tmp_path, tmp_path, True) == ({"AUTH_PASS": "cambia-esto"}, "server-go/.env.example")
    assert mer.plan(run, NETPULSE, tmp_path, tmp_path, True) is None               # ayni ad ikinci kez denenmez


def test_ci_value_is_used_but_a_github_secret_is_not(tmp_path):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "checks.yml").write_text(
        "jobs:\n  python:\n    steps:\n      - env:\n          SECRET_KEY: ci-not-a-real-secret\n        run: python -c 1\n"
        "      - env: {API_TOKEN: '${{ secrets.API_TOKEN }}'}\n        run: x\n", encoding="utf-8")
    assert mer.plan({}, FILESYNC, tmp_path, tmp_path, False)[0] == {"SECRET_KEY": "ci-not-a-real-secret"}
    assert mer.plan({}, ["API_TOKEN is required."], tmp_path, tmp_path, False) is None


def test_nothing_is_invented_and_rounds_are_bounded(tmp_path):
    # Fix #946: uygulamanin kendi bos SECRET_KEY'i artik uretilir; dis hizmet anahtari hala uydurulmaz
    (tmp_path / ".env.example").write_text("STRIPE_SECRET_KEY=\nA_KEY=1\n", encoding="utf-8")
    run = {}
    assert mer.plan(run, ["STRIPE_SECRET_KEY is required"], tmp_path, tmp_path, False) is None and run == {}
    assert mer.plan({mer.RETRY_KEY: [["X_A"], ["X_B"], ["X_C"]]}, ["A_KEY is required"], tmp_path, tmp_path, False) is None


def test_compose_env_file_repo_gets_the_whole_sample(tmp_path):
    text = 'DEBUG=True\nPORT=8080\nSECRET_KEY="replace-this-example-key"\nENCRYPT_KEY="this-key-should-be-exactly-32-ch"\n'
    for n in (".env", ".env.example"):
        (tmp_path / n).write_text(text, encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text("services: {web: {build: ., env_file: [.env]}}\n", encoding="utf-8")
    env, _ = mer.plan({}, REDIRECT, tmp_path, tmp_path, False)
    assert env == {"DEBUG": "True", "SECRET_KEY": "replace-this-example-key",
                   "ENCRYPT_KEY": "this-key-should-be-exactly-32-ch"}               # PORT kosucunundur


def test_apply_to_docker_and_native():
    cmd = ["docker", "run", "--rm", "-e", "A_B=1", "img"]
    assert mer.apply(cmd, {}, {"A_B": "x", "C_D": "y"})[0] == ["docker", "run", "-e", "C_D=y", "--rm", "-e", "A_B=1", "img"]
    assert mer.apply(["python"], {"A_B": "user", "C_D": ""}, {"A_B": "x", "C_D": "y"}) == (["python"], {"A_B": "user", "C_D": "y"})
    assert mer.apply(["python"], {"Z": "1"}, {}) == (["python"], {"Z": "1"})


@pytest.mark.parametrize("alive", [False, True])
def test_pipeline_retries_once_with_the_sample_value(tmp_path, monkeypatch, alive):
    _netpulse(tmp_path)
    started = []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            ok = "AUTH_PASS=cambia-esto" in cmd
            started.append(ok)
            for ln in [] if ok else NETPULSE[:2]:
                log_cb(ln)
            dead = None if ok or alive else 1
            return SimpleNamespace(poll=lambda: dead, returncode=dead)

        def free_port(self, *a):
            return []

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return started[-1]

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes, "CONTAINER_HEALTH_TIMEOUT_S", 1e9)
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        is_standard=True, ai_requirements=None, entrypoint=None, services=[], detected_files=[], framework="docker",
        install_command=None, run_command="docker run --rm --name rr_netpulse_8315 -p 8315:3000 -e PORT=3000 rr_netpulse"))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"n": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("n", RunRequest(port=8315)))
    assert started == [False, True] and runs["n"]["is_healthy"] is True
    assert not any("cambia-esto" in ln for ln in runs["n"]["logs"] if ln.startswith("[RETRY]"))
