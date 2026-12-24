"""Fix #441: eksik ortam degiskeniyle cikan uygulama, degeri reponun kendi dosyasinda varsa onunla yeniden denenir."""
import asyncio
import socket
import sys

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import missing_env_retry as me

# Gunluklerden aynen (trial-logs/iamngoni__veyra__e6357c8, katayama8000__axum-ddd-rust__982ce24, Koimsurai__sora-to-ki__944d65a)
VEYRA = ["--> Step 4: Launching application (Port: 8308)...",
         "     Running `target\\debug\\veyra-service.exe`",
         'Error: MissingEnvironmentVariable { name: "VEYRA_BIND_HOST" }',
         "error: process didn't exit successfully: `target\\debug\\veyra-service.exe` (exit code: 1)",
         "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
AXUM = ["--> Step 4: Launching application (Port: 8315)...",
        "     Running `target\\debug\\main.exe`",
        "thread 'main' (130240) panicked at src\\crates\\main\\src\\config\\connect.rs:37:45:",
        "MYSQL_USER must be set: NotPresent",
        "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace",
        "error: process didn't exit successfully: `target\\debug\\main.exe` (exit code: 101)"]
SORA = ["--> Step 4: Launching application (Port: 8315)...",
        "     Running `target/debug/koimsurai-web-backend`",
        "thread 'main' (14621) panicked at backend/src/main.rs:99:49:",
        "DATABASE_URL must be set: NotPresent",
        "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace"]
SORA_CMD = ('docker run --rm --name rr_soratoki_8315 -p 8315:13579 -e PORT=13579 -v C:/ws/sora-to-ki:/app -w /app rust:1 '
            'sh -c "cargo run -p koimsurai-web-backend --bin koimsurai-web-backend"')


def _write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _svc(cmd="PORT=8308 cargo run"):
    return {"framework": "rust", "run_command": cmd, "port": 8308}


@pytest.mark.parametrize("lines,name", [
    (VEYRA, "VEYRA_BIND_HOST"), (AXUM, "MYSQL_USER"), (SORA, "DATABASE_URL"),
    (['Error: Config(MissingSecret { name: "HOST" })'], "HOST"),
    (["config/application.rb:41:in `fetch': key not found: \"ENVIRONMENT\" (KeyError)"], "ENVIRONMENT"),
    (["KeyError: 'API_TOKEN'"], "API_TOKEN"),
    (["Missing required environment variable: SESSION_KEY"], "SESSION_KEY"),
    (["error: port in use"], None),
    (["note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace"], None),
])
def test_names_from_real_lines(lines, name):
    assert me.missing_name(lines) == name


def test_only_the_last_launch_counts():
    assert me.missing_name([*VEYRA, "--> Step 4: Launching application (Port: 1)...", "boom"]) is None


def test_env_file_next_to_app_moves_bind_port(tmp_path):
    _write(tmp_path, {".env": "VEYRA_BIND_HOST=127.0.0.1\nVEYRA_BIND_PORT=8080\nVEYRA_DATABASE_URL=\nVEYRA_ENV=development\nNODE_ENV=x\n"})
    run = {}
    out, name, source = me.plan_retry(run, VEYRA, _svc(), tmp_path, tmp_path)
    assert (name, source) == ("VEYRA_BIND_HOST", ".env")
    cmd, env = me.apply(run, ["PORT=8308", "cargo", "run"], {"A": "1"}, [], 8308)
    assert cmd == ["PORT=8308", "cargo", "run"]
    assert env == {"A": "1", "VEYRA_BIND_HOST": "127.0.0.1", "VEYRA_BIND_PORT": "8308", "VEYRA_ENV": "development"}


def test_dist_variant_and_sidecar_host_port(tmp_path):
    _write(tmp_path, {".env.mysql.dist": "MYSQL_HOST=db\nMYSQL_USER=myuser\nMYSQL_PASSWORD=mypassword\nMYSQL_NAME=mydatabase\nMYSQL_PORT=3306",
                      ".env.tidb.dist": "MYSQL_HOST=tidb\nMYSQL_USER=root\nMYSQL_PORT=4000\n"})
    run = {}
    assert me.plan_retry(run, AXUM, _svc(), tmp_path, tmp_path)[2] == ".env.mysql.dist"
    _, env = me.apply(run, ["cargo", "run"], {}, [{"name": "db", "port_pairs": [(3309, 3306)]}], 8315)
    assert env == {"MYSQL_HOST": "127.0.0.1", "MYSQL_USER": "myuser", "MYSQL_PASSWORD": "mypassword",
                   "MYSQL_NAME": "mydatabase", "MYSQL_PORT": "3309"}


def test_subpackage_template_in_container(tmp_path):
    _write(tmp_path, {".env": "SITE_URL=https://example.com\n", "backend/src/main.rs": "", "backend/.env.example":
                      "DATABASE_URL=sqlite:///usr/src/app/db/db.sqlite\nBIND_ADDR=127.0.0.1:3002\nJWT_SECRET=__x__\n"})
    run = {}
    out, _, source = me.plan_retry(run, SORA, _svc(SORA_CMD), tmp_path, tmp_path)
    assert source == "backend/.env.example"
    assert 'sh -c "mkdir -p /usr/src/app/db; cargo run' in out["run_command"]
    cmd, env = me.apply(run, ["docker", "run", "--rm", "-p", "8315:13579", "-e", "PORT=13579", "rust:1"], {}, [], 8315)
    assert env == {} and "BIND_ADDR=0.0.0.0:13579" in cmd and "DATABASE_URL=sqlite:///usr/src/app/db/db.sqlite" in cmd
    assert cmd.index("BIND_ADDR=0.0.0.0:13579") < cmd.index("rust:1")


def test_compose_service_environment_is_the_last_source(tmp_path):
    _write(tmp_path, {"docker-compose.yml": "services:\n  api:\n    build: .\n    environment:\n      HOST: \"0.0.0.0\"\n      KEY: ${NOPE}\n"})
    run = {}
    assert me.plan_retry(run, ['Error: Config(MissingSecret { name: "HOST" })'], _svc(), tmp_path, tmp_path)[2] == "compose servisi api"
    assert run[me.ENV_KEY] == {"HOST": "0.0.0.0"}


def test_no_value_in_repo_means_no_retry(tmp_path):
    _write(tmp_path, {".env": "VEYRA_BIND_HOST=\n", ".env.production.example": "VEYRA_BIND_HOST=1.2.3.4\n"})
    run = {}
    assert me.plan_retry(run, VEYRA, _svc(), tmp_path, tmp_path) is None and run == {}


def test_same_name_is_never_retried_twice(tmp_path):
    _write(tmp_path, {".env": "VEYRA_BIND_HOST=127.0.0.1\n"})
    run = {}
    assert me.plan_retry(run, VEYRA, _svc(), tmp_path, tmp_path)
    assert me.plan_retry(run, VEYRA, _svc(), tmp_path, tmp_path) is None


APP = """import http.server, os, sys
host = os.environ.get("VEYRA_BIND_HOST")
if not host:
    print('Error: MissingEnvironmentVariable { name: "VEYRA_BIND_HOST" }', flush=True)
    sys.exit(1)
http.server.HTTPServer((host, int(os.environ["VEYRA_BIND_PORT"])), http.server.SimpleHTTPRequestHandler).serve_forever()
"""


def test_real_pipeline_reaches_a_running_app(tmp_path):
    """Uctan uca: gercek surec ilk kosuda duser, boru hatti kurali cagirir, ikinci kosuda port yanit verir."""
    repo = _write(tmp_path / "veyra", {"app.py": APP, ".env.example": "VEYRA_BIND_HOST=127.0.0.1\nVEYRA_BIND_PORT=8080\n"})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    rid = "t441"
    routes.active_runs[rid] = {"status": StatusEnum.CLONING, "logs": [], "port": port}
    svc = ServiceConfig(framework="generic", run_command=f"{sys.executable} app.py".replace("\\", "/"), port=port)
    try:
        asyncio.run(routes._execute_pipeline(rid, RunRequest(local_path=str(repo), port=port, services=[svc])))
        run = routes.active_runs[rid]
        text = "\n".join(map(str, run["logs"]))
        assert run.get("is_healthy") is True, text[-3000:]
        assert "(Fix #441)" in text
    finally:
        routes.process_runner.stop(rid)
        routes.active_runs.pop(rid, None)


def test_django_environ_message_names_the_variable():  # Fix #604: exa-studio/ApiVault 47a9ef5
    line = "django.core.exceptions.ImproperlyConfigured: Set the DB_ENGINE environment variable"
    assert me.missing_name(["Traceback (most recent call last):", line]) == "DB_ENGINE"
