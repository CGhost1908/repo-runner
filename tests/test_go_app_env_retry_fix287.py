"""Fix #287: 'config file not found' + a single config/<local|dev> env dir + APP_ENV read in Go sources -> one retry with APP_ENV."""
from pathlib import Path

from backend.services import polyglot

CMD = 'docker run --rm --name rr_x -p 8301:8080 -v "/ws:/app" -w /app golang:1 sh -c "go run ."'
LOG = ["panic: config file not found", "goroutine 1 [running]:"]


def _repo(tmp_path: Path, envs=("local",), root_cfg=False, reads_env=True):
    for e in envs:
        (tmp_path / "config" / e).mkdir(parents=True)
        (tmp_path / "config" / e / "app.yaml").write_text("a: 1\n", encoding="utf-8")
    if root_cfg:
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config" / "app.yaml").write_text("a: 1\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir(parents=True)
    (tmp_path / "pkg" / "c.go").write_text('package c\nvar e = os.LookupEnv("APP_ENV")\n' if reads_env else "package c\n", encoding="utf-8")
    return tmp_path


def _plan(repo, run=None, lines=LOG, cmd=CMD):
    return polyglot.plan_go_app_env_retry(run if run is not None else {}, lines, {"run_command": cmd}, repo)


def test_single_local_env_dir_retries_with_app_env(tmp_path):  # go-eagle/eagle
    run = {}
    out, env = _plan(_repo(tmp_path, envs=("local", "docker")), run)  # `docker` is not a local-style dir name
    assert env == "local" and out["run_command"].startswith("docker run -e APP_ENV=local --rm")
    assert run[polyglot.GO_APP_ENV_RETRY_KEY] == "local"
    assert _plan(tmp_path, run) is None  # only once


def test_unchanged_without_signature_or_env_wiring(tmp_path):
    repo = _repo(tmp_path)
    assert _plan(repo, lines=["panic: nil pointer"]) is None
    assert _plan(repo, cmd=CMD.replace("docker run ", "docker run -e APP_ENV=prod ")) is None
    (repo / "pkg" / "c.go").write_text("package c\n", encoding="utf-8")
    assert _plan(repo) is None


def test_ambiguous_or_root_config_is_unchanged(tmp_path):
    assert _plan(_repo(tmp_path / "a", envs=("local", "dev"))) is None
    assert _plan(_repo(tmp_path / "b", root_cfg=True)) is None
    assert _plan(_repo(tmp_path / "c", envs=())) is None
